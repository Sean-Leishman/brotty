"""Claude Code sessions on other machines, those `machines` names in config.toml, each as you'd give it to ssh.

Nothing is installed there: this gateway sends its own code over ssh and runs it with that machine's python3 (3.10 or
later). It answers for that machine's tmux on a socket in a folder only you can open, which ssh brings here, and it's gone
a minute after this gateway stops asking. So a session there is read and answered by the same code as one here; its key
names the machine ("default@box/3"), and server.py passes any request for it on.
"""
import http.client, io, json, secrets, shlex, socket, subprocess, threading, time, zipfile
from pathlib import Path

import config

CODE = ("server", "board", "providers", "config", "login", "machines", "review", "search")
HERE = Path.home() / ".cache/brotty/machines"  # where ssh brings their sockets
RETRY_S = 30
START = """import os, sys
os.environ["LC_ALL"] = "C.UTF-8"  # with no locale tmux prints tabs as "_"
there = sys.argv[1]
os.mkdir(there, 0o700)
open(there + "/code.zip", "wb").write(sys.stdin.buffer.read(int(sys.argv[2])))
sys.path.insert(0, there + "/code.zip")
import server
server.serve_there(there)"""


class Wire(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("there", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


class Machine:
    def __init__(self, to):
        self.to, self.name = to, to.split("@")[-1]
        self.ssh = self.wire = None  # while it's connected: the process, and the socket it made here
        self.last = []
        self.missing = []
        self.connected = False

    def keep(self):
        """Stay connected, for as long as this gateway runs."""
        code = io.BytesIO()
        with zipfile.ZipFile(code, "w", zipfile.ZIP_DEFLATED) as z:
            for name in CODE:
                z.write(Path(__file__).with_name(f"{name}.py"), f"{name}.py")
        code = code.getvalue()
        HERE.mkdir(mode=0o700, parents=True, exist_ok=True)
        here = HERE / self.name
        while True:
            here.unlink(missing_ok=True)  # the last gateway's
            there = f"/tmp/brotty-{secrets.token_hex(8)}"
            self.ssh = p = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-L", f"{here}:{there}/s",
                                             self.to, f"exec python3 -c {shlex.quote(START)} {there} {len(code)}"], stdin=subprocess.PIPE)
            try:
                p.stdin.write(code)
                p.stdin.flush()
            except OSError:  # ssh has already given up, and said why
                pass
            self.wire = here
            p.wait()
            self.wire, self.last = None, []
            time.sleep(RETRY_S)

    def ask(self, method, path, body=None, timeout=30):
        """(status, type, body) of the gateway there. Raises OSError or HTTPException if it can't be reached."""
        if not self.wire:
            raise OSError("not connected")
        w = Wire(self.wire, timeout)
        try:
            w.request(method, path, body, {"X-Brotty": "1"})
            r = w.getresponse()
            return r.status, r.getheader("Content-Type", "application/json"), r.read()
        finally:
            w.close()

    def panes(self):
        """Its server.claude_panes(), named as this gateway's page and board know them; the last ones if it's slow to answer."""
        try:
            d = json.loads(self.ask("GET", "/panes", timeout=2)[2])
        except (OSError, http.client.HTTPException, ValueError):
            self.connected = False
            return self.last
        self.connected = True
        for p in d["panes"]:
            p.update(sock=f"{p['sock']}@{self.name}", machine=self.name, available=d["available"])
            if Path(p["path"]).is_relative_to(d["home"]):  # so that a lane there sits with its project here
                p["path"] = str(Path.home() / Path(p["path"]).relative_to(d["home"]))
        self.missing = [{**p, "machine": self.name} for p in d["missing"]]
        self.last = d["panes"]
        return self.last


known = {m.name: m for m in map(Machine, config.MACHINES)}


def start():
    for m in known.values():
        threading.Thread(target=m.keep, daemon=True).start()
