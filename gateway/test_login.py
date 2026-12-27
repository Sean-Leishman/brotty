"""Who gets in: with a password set, only someone who logged in, from anywhere; without Tailscale and without a password,
nobody; with Tailscale alone, this machine and the user's own devices.

Run: python3 gateway/test_login.py
"""
import http.client, os, subprocess, sys, tempfile, threading
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
import login, server

PHONE = {"X-Forwarded-For": "100.64.0.9", "Tailscale-User-Login": "me"}  # what `tailscale serve` adds, and anyone can type


def ask(port, method="GET", path="/settings", body=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
    r = c.getresponse()
    return r.status, r.read().decode(), r.getheader("Set-Cookie") or ""


def set_password(home, word):
    r = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("login.py"))], input=f"{word}\n{word}\n", text=True, capture_output=True,
                       env={**os.environ, "HOME": home, "XDG_CONFIG_HOME": home}, start_new_session=True)
    return r.returncode


def test_who_gets_in():
    with tempfile.TemporaryDirectory() as home:
        login.FILE = Path(home) / "brotty/password"
        http_server = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = http_server.server_port
        threading.Thread(target=http_server.serve_forever, daemon=True).start()
        code = lambda *a, **k: ask(port, *a, **k)[0]

        server.TAILSCALE, server.SELF_IP = True, "100.64.0.1"
        assert (code(), code(**PHONE), code(X_Forwarded_For="203.0.113.5")) == (200, 200, 403)
        for path in "/search?q=x", "/search/x", "/sessions/default@box/1/chat", "/on/box/commands?cwd=x":
            assert code(path=path, X_Forwarded_For="203.0.113.5") == 403

        server.TAILSCALE = False
        assert (code(), code(**PHONE), code("POST", "/approval/request", "{}", X_Brotty="1")) == (401, 401, 401)
        assert "brotty password" in ask(port, path="/")[1]
        assert code("POST", "/login", "password=") == 401

        for server.TAILSCALE in True, False:
            assert set_password(home, "too short") and not set_password(home, "correct horse battery")
            assert login.FILE.stat().st_mode & 0o777 == 0o600 and "correct" not in login.FILE.read_text()
            assert (code(), code(**PHONE), code(path="/agents"), code("POST", "/board/add", "{}", X_Brotty="1")) == (401,) * 4
            assert code("POST", "/login", "password=wrong") == 401
            status, _, cookie = ask(port, "POST", "/login", "password=correct+horse+battery", X_Forwarded_Proto="https")
            assert status == 303 and "HttpOnly" in cookie and "Secure" in cookie
            mine = cookie.split(";")[0]
            assert code(Cookie=mine) == 200 and code(Cookie="other=1; " + mine) == 200
            until, signed = mine.removeprefix("brotty=").split(".")
            assert code(Cookie=f"brotty={int(until) + 1}.{signed}") == 401
            old = f"brotty=1000000000.{login.sign(1000000000)}"
            assert code(Cookie=old) == 401
            assert not set_password(home, "a different password") and code(Cookie=mine) == 401


if __name__ == "__main__":
    test_who_gets_in()
    print("ok")
