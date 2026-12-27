# Agents with a desktop of their own

An agent here is a headless Claude Code with a virtual screen: a container with Chromium that it drives and you watch live, like a
video call. You talk or type to it, it says what it's doing, it asks before anything that has consequences, and you can take over.
This part is experimental, and isn't in the package: it needs podman and brotty's own folder.

## Setting it up

In brotty's folder, with the page built ([README](../README.md#try-it)):

    podman build -t localhost/brotty-desktop desktop
    desktop/run-container.sh                 # the first agent's desktop, and the proxy all of them share
    uv run --no-project --with faster-whisper python gateway/server.py    # instead of the `brotty` command

As a service, `systemctl --user edit brotty-gateway` with brotty's folder in it:

    [Service]
    WorkingDirectory=%h/brotty
    ExecStartPre=-/usr/bin/podman start brotty-egress brotty-desktop
    ExecStart=
    ExecStart=%h/.local/bin/uv run --no-project --quiet --with faster-whisper python gateway/server.py

Agents are the last group in the list. + → Named agent makes another, up to 3 at once; each has its own files, conversation and
log, and they share the proxy, the allowed sites and the daily cap. `./run.sh "<task>"` does one task without the page.

Every run is in `runs/<name>/`: `stream.jsonl` (Claude's output, with the cost), `actions.jsonl` (every tool call) and a picture per
step. The page replays them, under ⋯.

## What it may do

**Money.** A task stops at $2 (`BROTTY_TASK_CAP_USD`) or 60 steps (`BROTTY_MAX_STEPS`), and all of a day's runs together at $10.

**Files.** It reads `~/Projects` and writes only in `~/brotty-scratch/`. Your keys and logins, and `.env` files, are denied. To change a
project it calls `open_workspace`, which gives it a [jj](https://github.com/jj-vcs/jj) workspace on top of your current change (the
repository gets a `.jj/`; git still works). It can't push. You see its work as `brotty@`, and decide:

    jj squash --from brotty@ --into @   # take its work into yours
    jj undo                             # reverse the last operation, its or yours

**Commands** run only if `bwrap` and `socat` are installed, inside Claude Code's sandbox.

**Approvals.** Before it submits, sends, buys, posts or deletes anything it must ask, and waits for your tap on the page. No answer
within 5 minutes is a no. If no page is open, the Telegram bot sends a link.

**Network.** The desktop has none. Its only way out is a small proxy in a container of its own (`gateway/egress.py`), which resolves
names itself and connects only to public addresses, so nothing on your own network can be reached, even by name. Sites must be on
`~/.local/state/brotty/egress/allow.txt`; the agent asks for one with `request_site`, and your approval adds it. It can't
see or write the list.

**The browser's tools** (Playwright MCP) run inside the container, because one of them can run any code in its server's process.
That tool is denied as well.

**The page's own commands** (tasks, approvals, take-over) are refused when they come from a desktop, and so is any POST without brotty's own
header, so a website can't give brotty orders.

## Your own rules

What only your agents may do or must know goes in `~/.config/brotty/agent/`; each file is optional:

- `settings.json` is merged into `agent/settings.json` (Claude Code's settings: permissions and sandbox). Lists are joined, so it can add
  a rule but not drop one.
- `mcp.json` adds tool servers to `agent/mcp.json`, or replaces one by its name.
- `SYSTEM.md` follows `agent/SYSTEM.md` in the prompt.
