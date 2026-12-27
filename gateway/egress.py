"""The desktop container's only way out (it runs with --network none).

Runs in its own small container (brotty-egress), serving an HTTP/HTTPS forward proxy on a Unix
socket shared with the desktop container. It resolves names itself and connects only to public
addresses, so the desktop can't reach the home network, the tailnet or this box, even through a
name that resolves to one of them. Sites must be on allow.txt; anything else is refused quietly
(a page pulls in dozens of ad and tracking hosts, and asking about each would bury the user in
cards). brotty asks for a site by name with its request_site tool; approving appends it here."""
import asyncio, ipaddress, os, socket, time
from pathlib import Path

STATE = Path(os.environ.get("EGRESS_STATE", "/egress"))
# Only sock/ is mounted into the desktop (read-only): it must not see or write the list or the answers.
SOCK, ALLOW, LOG = STATE / "sock" / "proxy.sock", STATE / "allow.txt", STATE / "requests.log"


def log(verdict, host):
    with LOG.open("a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {verdict} {host}\n")


def on_list(host):
    rules = [l.strip().lower() for l in ALLOW.read_text().splitlines()] if ALLOW.exists() else []
    return any(r == "*" or host == r or host.endswith("." + r) for r in rules if r and not r.startswith("#"))


def public_addr(host, port):
    """First public address for host, or None. Connecting to this exact address (not the name
    again) stops a name from being re-pointed at a private one between check and use."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return None
    for *_, addr in infos:
        if ipaddress.ip_address(addr[0]).is_global:
            return addr[0]
    return None


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


async def refuse(w, host, why):
    log(why, host)
    w.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
    w.close()


async def handle(client_r, client_w):
    try:
        head = await client_r.readuntil(b"\r\n\r\n")
        method, target, _ = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ", 2)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError):
        return client_w.close()
    if method == "CONNECT":
        host, _, port = target.rpartition(":")
    else:  # plain http: absolute URI
        host, _, port = target.split("://", 1)[-1].split("/", 1)[0].partition(":")
        port = port or "80"
    host = host.strip("[]").lower()
    addr = await asyncio.to_thread(public_addr, host, int(port))
    if addr is None:  # checked first, so private names never even raise an approval card
        return await refuse(client_w, host, "private")
    if not on_list(host):
        return await refuse(client_w, host, "deny")
    try:
        up_r, up_w = await asyncio.wait_for(asyncio.open_connection(addr, int(port)), 15)
    except (OSError, asyncio.TimeoutError):
        client_w.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        return client_w.close()
    log("allow", host)
    if method == "CONNECT":
        client_w.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    else:
        up_w.write(head)  # forward the request as sent
    await asyncio.gather(pipe(client_r, up_w), pipe(up_r, client_w))


async def main():
    SOCK.parent.mkdir(parents=True, exist_ok=True)
    SOCK.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(handle, path=str(SOCK))
    SOCK.chmod(0o666)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
