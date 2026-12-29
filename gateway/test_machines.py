"""A session on another machine is shown and answered like one here, and goes when that machine does. The other machine is
a folder on this one: `ssh` is a script that runs the command there.

Run: python3 gateway/test_machines.py
"""
import http.client, json, os, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))

SSH = """#!/bin/sh
while [ $# -gt 2 ]; do [ "$1" = -L ] && { here=${2%%:*}; there=${2#*:}; }; shift; done
ln -s "$there" "$here"
export HOME="$FAR" TMUX_TMPDIR="$FAR"; exec sh -c "$2"
"""
CLAUDE = """printf '%s\\n' '────────────────────' ' Bash command' '   make' ' Do you want to proceed?' ' ❯ 1. Yes' '   2. No' ' esc to cancel'
read -rsn1 key; clear; echo "$key" > "$HOME/pressed"; sleep 60
"""


def until(what, s=15):
    end = time.time() + s
    while not (got := what()):
        assert time.time() < end, "it never came"
        time.sleep(0.1)
    return got


def test_a_session_on_another_machine():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(HOME=tmp, TMUX_TMPDIR=tmp)
        os.environ.pop("XDG_CONFIG_HOME", None)
        import board, machines, server
        far, tools = Path(tmp) / "far", Path(tmp) / "bin"
        lane = far / "Projects/.worktrees/app/fix"
        lane.mkdir(parents=True); tools.mkdir(); (far / ".claude/sessions").mkdir(parents=True)
        (tools / "ssh").write_text(SSH); (tools / "ssh").chmod(0o755); (far / "claude.sh").write_text(CLAUDE)
        os.environ.update(FAR=str(far), PATH=f"{tools}:{os.environ['PATH']}")
        tmux = lambda *a: subprocess.run(["tmux", "-f", "/dev/null", "-L", "default", *a], capture_output=True, text=True,
                                         env={k: v for k, v in os.environ.items() if k != "TMUX"} | {"HOME": str(far), "TMUX_TMPDIR": str(far)})
        started = tmux("new-session", "-d", "-x", "80", "-y", "24", "-c", str(lane), f"exec bash -c 'exec -a claude bash {far}/claude.sh'")
        assert not started.returncode, started.stderr
        machines.HERE = Path(tmp) / "here"
        box = machines.known["box"] = machines.Machine("me@box")
        threading.Thread(target=box.keep, daemon=True).start()
        here = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=here.serve_forever, daemon=True).start()
        server.TAILSCALE = True  # so that this test's own requests are let in

        def ask(method, path, body=None):
            c = http.client.HTTPConnection("127.0.0.1", here.server_port, timeout=10)
            c.request(method, path, json.dumps(body) if body else None, {"X-Brotty": "1"})
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"null")
        try:
            [pane] = until(lambda: (p := box.panes()) and p[0]["menu"] and p)
            assert (pane["sock"], pane["machine"], pane["state"]) == ("default@box", "box", "needs you")
            assert "box" not in ask("GET", "/threads")[1]["offline"]
            [group] = board.tree([pane], [{"name": "App", "dir": str(Path.home() / "Projects/app"), "session": "app"}], [])["groups"]
            assert (group["name"], group["threads"][0]["lane"]) == ("App", "fix")  # with the project's own threads

            key = f"/sessions/default@box/{pane['n']}"
            status, chat = ask("GET", key + "/chat")
            assert status == 200 and chat["menu"] == pane["menu"]
            assert ask("POST", key + "/send", {"text": "1", "enter": False, "menu": {**pane["menu"], "text": "another"}})[0] == 409
            assert ask("POST", key + "/send", {"text": "1", "enter": False, "menu": pane["menu"]})[0] == 200
            until((far / "pressed").exists)
            assert ask("GET", "/sessions/default@elsewhere/1/chat")[0] == 404

            folder = (box.wire.resolve()).parent
            box.ssh.terminate()
            until(lambda: not box.wire)
            assert box.panes() == [] and ask("GET", key + "/chat")[0] == 502 and not folder.exists()
            assert "box" in ask("GET", "/threads")[1]["offline"]
        finally:
            tmux("kill-server")
            if box.wire:
                box.ssh.terminate()
            here.shutdown()


if __name__ == "__main__":
    test_a_session_on_another_machine()
    print("ok")
