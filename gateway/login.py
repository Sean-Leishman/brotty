"""The password, for reaching the page without Tailscale. Once one is set, everything needs it, on this machine too: a proxy
in front, or another user here, looks the same as you do. Set it with `brotty password`; that also logs every device out.
"""
import getpass, hashlib, hmac, html, os, re, secrets, sys, threading, time

import config

FILE = config.FILE.with_name("password")  # salt:hash. Whoever reads it can log in, so only you can
DAYS = 90
one_at_a_time = threading.Lock()


def stored():
    return FILE.read_text().strip() if FILE.exists() else ""


def digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def right(password):
    """Guesses are taken one a second, whoever makes them."""
    if not (kept := stored()) or not one_at_a_time.acquire(timeout=10):
        return False
    try:
        salt, want = kept.split(":")
        ok = hmac.compare_digest(digest(password, salt), want)
        time.sleep(0 if ok else 1)
        return ok
    finally:
        one_at_a_time.release()


def sign(until):
    return hmac.new(stored().encode(), str(until).encode(), "sha256").hexdigest()


def cookie():
    until = int(time.time()) + DAYS * 86400
    return f"brotty={until}.{sign(until)}"


def valid(cookies):
    m = re.search(r"(?:^|;\s*)brotty=(\d{1,12})\.([0-9a-f]{64})(?:;|$)", cookies or "")
    return bool(m and stored()) and int(m[1]) > time.time() and hmac.compare_digest(sign(int(m[1])), m[2])


def page(wrong=False):
    ask = '<form method="post" action="/login"><label for="p">Password</label><input id="p" name="password" type="password" ' \
          'autocomplete="current-password" autofocus required><button>Log in</button></form>'
    say = "That's not the password." if wrong else "" if stored() else "No password is set yet. On the server, run: brotty password"
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>brotty</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>
body {{ margin: 0; min-height: 100dvh; display: grid; place-content: center; background: #1a1b26; color: #c0caf5; font: 16px system-ui, sans-serif }}
main, form {{ display: grid; gap: 12px; width: min(300px, 80vw) }} h1 {{ font-size: 18px; margin: 0 }} p {{ margin: 0; color: #e0af68 }}
input, button {{ font: inherit; padding: 12px; border-radius: 8px; border: 1px solid #565f89; background: #24283b; color: inherit }}
button {{ background: #7aa2f7; color: #1a1b26; border: 0; font-weight: 600 }}
</style><main><h1>brotty</h1>{f'<p role="alert">{html.escape(say)}</p>' if say else ""}{ask if stored() else ""}</main></html>""".encode()


if __name__ == "__main__":
    password = getpass.getpass("New password: ")
    if len(password) < 12:
        sys.exit("Use at least 12 characters: whoever has it can run anything on this server as you.")
    if getpass.getpass("Again: ") != password:
        sys.exit("Those weren't the same.")
    salt, new = secrets.token_hex(16), FILE.with_suffix(".new")
    new.unlink(missing_ok=True)
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(f"{salt}:{digest(password, salt)}\n")
    new.replace(FILE)
    print("Set. Every device has to log in with it now.")
