# Setting it up

The [README](../README.md#try-it) gets brotty running. This is what you may want after that; none of it is required.

- [Keep it running](#keep-it-running)
- [Open it from somewhere else](#open-it-from-somewhere-else)
- [Alerts](#alerts)
- [More machines](#more-machines)
- [Settings](#settings)
- [In a container](#in-a-container)
- [Where it keeps things](#where-it-keeps-things)

## Keep it running

In brotty's folder, with systemd:

    mkdir -p ~/.config/systemd/user && cp gateway/brotty-gateway.service ~/.config/systemd/user/
    systemctl --user enable --now brotty-gateway && loginctl enable-linger

To update it: `git pull`, build the page and `uv tool install --reinstall .` as before, then `systemctl --user restart brotty-gateway`.

## Open it from somewhere else

By default, brotty listens on `localhost:8765`. It binds to loopback because whoever gets in can run anything on the machine as you.
Anything that brings that address to your phone or laptop will work.

If the port is taken, set `port = 8877` in `~/.config/brotty/config.toml` and restart brotty. Open http://localhost:8877 and use the
new port as the destination in any tunnel or reverse proxy. The examples below use the default port.

- **An SSH tunnel**, with nothing to set up: `ssh -L 8765:localhost:8765 <your machine>`, then open http://localhost:8765.
- **A VPN or private network** that can pass a local port on. With Tailscale that is `tailscale serve --bg 8765`.
- **A web server in front of it**, with HTTPS. With Caddy, `brotty.example.com { reverse_proxy 127.0.0.1:8765 }` is all of it.

Whichever you choose:

- **Set a password** with `brotty password`. A login lasts 90 days, and setting the password again ends them all. Where Tailscale is
  installed, brotty works without one until you set it, and lets in the machine itself and everyone on your Tailscale network.
- **Use HTTPS**, unless the way there is already encrypted, as a tunnel or a VPN is. Otherwise the password can be read on the way. Phones
  also refuse the microphone without it.
- **A web server** has to pass `/events` on without buffering, and set `X-Forwarded-For` and `X-Forwarded-Proto`. Caddy does.

On the phone, Share → Add to Home Screen makes it an app.

## Alerts

brotty can send a Telegram message when a session has a question or finishes, with a link straight to it. Make a bot with @BotFather,
send it /start, and run `scripts/telegram-setup.sh`. The switches are under ⋯ on the page. You get at most 20 an hour.

## More machines

brotty can show the sessions of other machines too. List them under `machines` in the settings. They need tmux, python3 (3.10 or later)
and an `ssh` that asks for no password. Nothing is installed there: brotty sends its own code over that connection, and it ends and removes
itself about a minute after brotty stops asking. Search and starting a new project session use brotty's own machine.
Switching and restoring use the machine where the agent ran. Put the signed-in commands you use (`claude`, `codex`,
`opencode`, `pi`) on the gateway's PATH there. Each machine keeps the last known session locations in
`~/.local/state/brotty/sessions.json` and private handoff files in `~/.local/state/brotty/handoffs/`. Delete handoff
files once the new agent has read them if you don't want to keep a copy.

## Usage reports

If you export plan usage, link the Prometheus text file to `~/.config/brotty/codex_usage.prom` or the equivalent
for `claude`, `opencode` or `pi`. Each window needs both values. Reset times are Unix seconds.

    codex_rate_limit_used_percent{window="five_hour"} 32
    codex_rate_limit_resets_at_seconds{window="five_hour"} 1900000000

Use `seven_day` for a weekly window. The other metric prefixes are `claude_code`, `opencode` and `pi`.
Missing or expired reports show no estimate. brotty doesn't spend a request to check your balance.

## Settings

`~/.config/brotty/config.toml`. The file is optional, and so is every line:

    projects = "~/Projects"             # each repository in this folder is a project
    port = 8765                        # local listening port
    url = "https://brotty.example.com"  # where you open the page, for the links in alerts
    machines = ["me@other-box"]         # as you'd give them to ssh
    board = "~/notes/Agents.md"         # the agent board; ~/.local/share/brotty/board.md if left out

Two optional extras are chosen when you install: `uv tool install '.[voice]'` lets you talk to your sessions, and `'.[meaning]'` finds
conversations by what they mean, not only by their words.

Two more settings are for connecting brotty to something of your own:

**`project_list = "<command>"`**, if a folder of repositories isn't how you keep your projects. The command prints JSON:
`[{"name", "dir", "session", "next": []}]`, where `session` is the project's tmux session and `next` is what's to be done. It can add
`overview`, `last`, `last_date`, `next_date` and `stale` (a warning), which the page shows as the project's notes, and `notes`, a folder that
agents started from the board are pointed to.

**`sso = "<file>"`**, if a web server in front of brotty already logs people in. The file has `HOST_LAN_IP=` and `BROTTY_PROXY_SECRET=`.
brotty then also listens on port 8766 of that address, and trusts a request that has the secret in `X-Brotty-Proxy` and a name in
`Remote-User`. The web server must set both headers itself, over whatever it was sent, and set `Remote-User` only for someone who has logged in.

## In a container

For a machine with podman or Docker but without uv or Node. Only brotty is in it: tmux, Claude Code and your sessions stay outside, and
it reaches them through your home folder, `/tmp` (tmux's socket) and the list of processes. So it's no sandbox: whoever gets
into brotty can still run anything as you.

    podman build --build-arg TMUX=$(tmux -V | cut -d' ' -f2) -t brotty .
    podman run -d --name brotty --restart=always --userns=keep-id --network=host --pid=host --security-opt=label=disable \
      -v "$HOME:$HOME" -v /tmp:/tmp -v /etc/localtime:/etc/localtime:ro -e HOME -e PATH="/usr/local/bin:$PATH" brotty
    podman exec -it brotty brotty password     # always needed here

With Docker, use `docker` for `podman`, and `--user=$(id -u):$(id -g) -v /etc/passwd:/etc/passwd:ro` for `--userns=keep-id`. For podman
to start it with the machine: `systemctl --user enable podman-restart && loginctl enable-linger`.

- Start tmux yourself first, as brotty doesn't do that from here.
- Build it again when tmux is updated: another version may not answer it.
- It has no voice, no search by meaning and no jj. For Claude to start lanes itself, `agent-lane` has to be outside, from the package.

## Where it keeps things

Nothing leaves the machine, except alerts if you set them up. The speech and search models are fetched once from Hugging Face.

- `~/.config/brotty/`: settings, the password's hash, the Telegram token
- `~/.local/state/brotty/`: pictures you sent, state
- `~/.local/share/brotty/`: the board, and what Diff needs to read jj repositories
- `~/.cache/brotty/search.db`: the search index, which can be deleted at any time
- `~/Projects/.worktrees/`: the copies lanes work in
