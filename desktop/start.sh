#!/bin/sh
# Virtual screen, window manager, the way out, then the browser brotty drives.
# A killed container leaves these behind, and Xvfb then refuses to start.
rm -f /tmp/.X1-lock /tmp/.X11-unix/X1
Xvfb :1 -screen 0 ${WIDTH}x${HEIGHT}x24 -nolisten tcp &
sleep 1
# Debian 13's fluxbox can't draw its default wallpaper and pops an error over the screen;
# a plain background avoids it.
mkdir -p ~/.fluxbox && echo 'background: none' > ~/.fluxbox/overlay
fbsetroot -solid '#2b2b2b'
fluxbox >/dev/null 2>&1 &
# No network in here (--network none): the only route out is the host's proxy, on a mounted
# socket, relayed to a local port for programs that only speak TCP proxies.
socat TCP-LISTEN:3128,bind=127.0.0.1,fork,reuseaddr UNIX-CONNECT:/home/agent/egress/proxy.sock &
# Kept running: if brotty or a page closes the window, it comes back. Chromium's own sandbox
# stays on (user namespaces work in this container), so a page exploit is held per-process.
# Browser on top; the strip below is the read-only terminal.
while true; do
  chromium --no-first-run --no-default-browser-check --window-position=0,0 --window-size=1280,560 \
    --proxy-server=http://127.0.0.1:3128 \
    --remote-debugging-port=9222 --user-data-dir=/home/agent/.config/chromium about:blank \
    >/dev/null 2>&1
  sleep 1
done &
# Read-only view of what brotty's Claude Code is doing (the gateway writes the log on the host;
# it's mounted read-only, and tail ignores typing).
while true; do
  xterm -u8 -T "brotty · Claude Code (read-only)" -fa "DejaVu Sans Mono" -fs 9 -bg "#111111" -fg "#dddddd" \
    -geometry 200x11+0+585 -e tail -n 200 -F /home/agent/console/live.log >/dev/null 2>&1
  sleep 1
done &
wait
