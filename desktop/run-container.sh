#!/bin/sh
# (Re)create an agent's desktop container. Everything that makes it a boundary lives here.
# Usage: run-container.sh [agent-id] [name] [light]   (default agent: brotty)
#        light: no screen or browser, just the egress relay; the agent works through its shell tool
#        run-container.sh --egress              (recreate the shared egress proxy, e.g. after editing egress.py)
set -e
REPO=$(cd "$(dirname "$0")/.." && pwd)
E="$HOME/.local/state/brotty/egress"
# Every desktop and the egress proxy share one SELinux level so desktops may connect to the
# proxy's socket; a container can't connect to a socket owned by a host process at all.
LEVEL=s0:c321,c654

start_egress() {
  mkdir -p "$E/sock"; touch "$E/requests.log"
  # The proxy runs as nobody (an unprivileged host subuid), so it needs these writable; allow.txt
  # is written only by the request_site tool on the host, and the proxy only reads it.
  chmod 777 "$E/sock"; chmod 666 "$E/requests.log"
  test -f "$E/allow.txt" || printf '%s\n' "# Sites the desktops may reach (a line covers its subdomains)." \
    "# Base: common page infrastructure." fonts.googleapis.com fonts.gstatic.com "# Approved:" > "$E/allow.txt"
  podman rm -f brotty-egress >/dev/null 2>&1 || true
  podman run -d --name brotty-egress --init --user 65534:65534 \
    --cap-drop=ALL --security-opt=no-new-privileges --security-opt label=level:$LEVEL \
    --memory=256m --pids-limit=256 \
    -v "$E:/egress:Z" \
    -v "$REPO/gateway/egress.py:/egress.py:ro,Z" \
    docker.io/library/python:3.13-slim python /egress.py >/dev/null
}

if [ "$1" = "--egress" ]; then start_egress; exit; fi
podman container exists brotty-egress && podman start brotty-egress >/dev/null || start_egress

AID=${1:-brotty}
NAME=${2:-$AID}
case "$AID" in *[!a-z0-9]*|"") echo "bad agent id: $AID" >&2; exit 1;; esac
if [ "$AID" = brotty ]; then C=brotty-desktop; WORK=brotty-work; else C=brotty-desktop-$AID; WORK=brotty-work-$AID; fi
X="$HOME/brotty-scratch/browser/$AID"; CONSOLE="$HOME/.local/state/brotty/console/$AID"
mkdir -p "$X" "$CONSOLE"
# The container's user is an unprivileged host subuid (no --userns=keep-id), so its shared
# folder must be writable by others; it holds only uploads and downloads.
chmod 1777 "$X"
# Programs may run only from /home/agent/work (a podman volume, kept across restarts); everywhere
# else that's writable is noexec. Downloads land in the noexec shared folder, so the allowlist is
# what really limits what can arrive and be run.
# SYS_CHROOT is the one capability Chromium's sandbox needs: a new user namespace inherits the
# bounding set, and its zygote chroots each renderer into an empty directory.
podman rm -f "$C" >/dev/null 2>&1 || true
if [ "${3:-}" = light ]; then
  # Same boundary as a desktop (no network but the allowlisted proxy, read-only root, noexec
  # outside work/), without Xvfb and Chromium: the relay to the egress proxy is all it runs.
  SIZE="--memory=1g --cpus=2 --pids-limit=512 --label brotty.light=1"
  CMD="socat TCP-LISTEN:3128,bind=127.0.0.1,fork,reuseaddr UNIX-CONNECT:/home/agent/egress/proxy.sock"
else
  SIZE="--memory=4g --cpus=4 --pids-limit=2048 --shm-size=1g"
  CMD=""
fi
# shellcheck disable=SC2086  # SIZE and CMD are word lists
podman run -d --name "$C" --init --security-opt label=level:$LEVEL \
  --label brotty.agent="$AID" --label brotty.name="$NAME" \
  --cap-drop=ALL --cap-add=SYS_CHROOT --security-opt=no-new-privileges \
  $SIZE \
  --network=none \
  --read-only --tmpfs /tmp:rw,noexec,nosuid,size=512m \
  --tmpfs /home/agent:rw,noexec,nosuid,size=2g,U,mode=700 \
  -v "$WORK:/home/agent/work:exec,nosuid,U" \
  -v "$X:/home/agent/exchange:Z,noexec,nosuid" \
  -v "$CONSOLE:/home/agent/console:ro,Z" \
  -v "$E/sock:/home/agent/egress:ro,Z" \
  localhost/brotty-desktop $CMD
