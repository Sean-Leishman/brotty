# brotty

Your Claude Code sessions, from your phone. brotty is a web page for the server or desktop your sessions run on: it finds every
Claude Code running in tmux there, shows what needs you, and lets you read, answer and steer each one from anywhere.

<p>
<img src="docs/computer.png" width="74%" alt="On a computer: the list of sessions, an orchestrator's chat, and one of its lanes' diffs, side by side">
<img src="docs/phone.png" width="23%" alt="On a phone: the questions that wait for you, with their answers as buttons">
</p>

- **What needs you comes first.** Permission questions from every session in one list, answered with a tap.
- **Read and write.** A session is a chat, with Claude's real screen a tap away. Messages you send while it works are queued.
- **Review what changed.** Diffs with comments on lines, which go back to Claude as one message.
- **Many agents at once.** `agent-lane` gives each agent its own copy of the repo and its own tmux window; brotty nests them
  under the session that started them, across machines.
- **Search** everything you and Claude have ever said on the machine.
- On a computer, panes tile and move with tmux's keys.

There is nothing to sign up for. It's a Python server without dependencies and a page; Claude Code runs as it always does, with your
own login. It's a personal tool made public: it works well for its author, and things may still change.

## Install

On the machine your sessions run on, you need Linux with tmux, git, bash, Python 3.11 or later, [uv](https://docs.astral.sh/uv/),
Node 22 to build the page, and Claude Code, logged in.

    git clone https://github.com/Sean-Leishman/brotty && cd brotty
    (cd web && npm ci && npm run build)
    uv tool install .            # or '.[voice]', to talk to your sessions; '.[meaning]', to search by meaning
    brotty password              # whoever has it can do anything on this machine that you can
    brotty                       # http://localhost:8765

Open a tmux window, start `claude` in it, and it's on the page. To build the page on another computer, run `uv build --wheel` there and
install the file it makes.

To keep it running, copy `gateway/brotty-gateway.service` to `~/.config/systemd/user/`, then:

    systemctl --user enable --now brotty-gateway && loginctl enable-linger

### Reaching it from your phone

**Whoever gets into brotty can run anything on that machine as you**, so it listens only on the machine itself. Choose one way in:

- **An HTTPS proxy** on the same machine. For Caddy, `brotty.example.com { reverse_proxy 127.0.0.1:8765 }` is all of it. Another proxy
  must pass `/events` on without buffering and set `X-Forwarded-Proto`. Without HTTPS the password can be read on the way, and
  phones refuse the microphone.
- **An SSH tunnel:** `ssh -L 8765:localhost:8765 <server>`, then http://localhost:8765.
- **`tailscale serve --bg 8765`**. brotty then works without a password too, and lets in this machine and everyone on your tailnet, so
  set one if you share it. Don't put another proxy in front of it without a password: requests from one that doesn't send
  `X-Forwarded-For` look like the machine's own.
- **A proxy that logs you in itself**, such as Traefik with Authelia: see `sso` below.

With a password set, everything asks for it, on the machine too. A login lasts 90 days; setting the password again ends them all.
On the phone, Share → Add to Home Screen makes it an app.

### In a container

For a machine with podman or Docker but without uv or Node. Only brotty is in it: tmux, Claude Code and your sessions stay outside, and
it reaches them through your home folder, `/tmp` (tmux's socket) and the list of processes. So it's no sandbox: whoever gets
into brotty can still run anything as you.

    podman build --build-arg TMUX=$(tmux -V | cut -d' ' -f2) -t brotty .
    podman run -d --name brotty --restart=always --userns=keep-id --network=host --pid=host --security-opt=label=disable \
      -v "$HOME:$HOME" -v /tmp:/tmp -v /etc/localtime:/etc/localtime:ro -e HOME -e PATH="/usr/local/bin:$PATH" brotty
    podman exec -it brotty brotty password     # always needed here, behind `tailscale serve` too

With Docker, use `docker` for `podman`, and `--user=$(id -u):$(id -g) -v /etc/passwd:/etc/passwd:ro` for `--userns=keep-id`. For podman
to start it with the machine: `systemctl --user enable podman-restart && loginctl enable-linger`. Start tmux yourself first, as
brotty doesn't do that from here, and build it again when tmux is updated: another version may not answer it. It has no voice, no
search by meaning and no jj, and for Claude to start lanes itself `agent-lane` has to be outside, from the package.

## Settings

`~/.config/brotty/config.toml`, and every line is optional:

    projects = "~/Projects"             # each repository in it is a project
    url = "https://brotty.example.com"  # where you open the page, for the links in alerts; Tailscale's address if left out
    machines = ["me@other-box"]         # their sessions are shown too; as you'd give them to ssh
    board = "~/notes/Agents.md"         # the agent board; ~/.local/share/brotty/board.md if left out
    project_list = "~/bin/projects"     # a command that says what the projects are instead
    sso = "~/proxy/.env"                # for a proxy that logs you in itself

    [lessons]                           # a session that teaches, if you have a /teach command: read aloud, answered by voice
    tmux = "study:lessons"              # its tmux server and session
    start = "cd ~/notes && claude"      # what starts Claude in a shell there

**`project_list`** prints JSON: `[{"name", "dir", "session", "next": []}]`, where `session` is the project's tmux session. It can add
`overview`, `last`, `last_date`, `next`, `next_date` and `stale` (a warning), which the page shows as the project's notes, and
`notes`, a folder that agents started from the board are pointed to.

**`sso`** names a file with `HOST_LAN_IP=` and `BROTTY_PROXY_SECRET=`. brotty then also listens on port 8766 of that address, and
trusts a request that has the secret in `X-Brotty-Proxy` and a name in `Remote-User`. The proxy must set both headers itself, over
whatever it was sent, and set `Remote-User` only for someone who has logged in.

**Telegram alerts:** when a session starts waiting on a question or finishes, with a link straight to it. Make a bot with
@BotFather, send it /start, and run `scripts/telegram-setup.sh`. The switches are under ⋯ on the page; at most 20 alerts an hour.

What a machine doesn't have, the page leaves out.

## Using it

**The list** holds everything that runs, as project → orchestrator → lanes. **Needs you** is on top: questions first, then work to
review, then sessions that finished and you haven't looked at. A question with plain options is answered right there, but
only when all of it was on Claude's screen; brotty checks that Claude is still asking the same thing before it presses a key.

**A session** has three views: **Chat**, read from its transcript; **Claude**, its real screen, with keys; and **Diff**. The message
box takes pictures (and videos, as frames), and `/` lists the session's commands. In Voice mode, hold the microphone to talk: the words
land in the box for you to check, never straight in the session.

**Diff** shows what isn't committed, or the last commit; tap its name to pick others, or everything since main. Tap a line to
comment. **Send** gives Claude every comment it hasn't had, each with its code, and its answers appear in the thread. It works in git and
[jj](https://github.com/jj-vcs/jj) repositories, and it's the same review as in [tuicr](https://github.com/agavra/tuicr) and
[tuicr-review.nvim](https://github.com/Sean-Leishman/tuicr-review.nvim). Comments need `tuicr` and `jq`.

**On a computer** panes tile. The prefix is `C-a`: `e` next that needs you, `h j k l o` move, `n p` next and previous session, `z` zoom,
`x` close, `/` search.

**Search** finds sessions and projects by name, then what was said in any conversation Claude Code still has, open or closed, then,
with `[meaning]`, what's close in meaning. `you:` `claude:` `in:` `file:` `"exact words"` and `-without` narrow it.

**The agent board** is a Markdown file of cards: Queued → Running → Needs you → Review → Done. Queue a task with +, start it with ▶, and
its card follows the session. `brotty board` prints it. To answer every session's questions without leaving tmux (needs fzf):

    bind A display-popup -E -w 90% -h 80% 'brotty board ask'

**Lanes.** `agent-lane new <lane> claude "<task>"`, in a repository, starts an agent in its own copy of it, with its own tmux window;
`agent-lane` alone asks for the rest. For Claude to split work over lanes itself, give it the skill:

    mkdir -p ~/.claude/skills && ln -s "$(uv tool dir)/brotty/share/brotty/skills/lanes" ~/.claude/skills/

**Other machines** in `machines` need tmux, python3 (3.10 or later) and an `ssh` that asks for no password; nothing is installed there.
brotty sends its own code over that connection, which ends and removes itself about a minute after brotty stops asking. Search,
and starting or resuming a session, work only on brotty's own machine.

**Agents with a desktop of their own.** From a checkout, brotty can also run agents that work in a browser on their own virtual screen
while you watch, talk to them and take over: [docs/desktop-agents.md](docs/desktop-agents.md).

## Where it keeps things

Nothing leaves the machine, except alerts if you set up Telegram, and the speech and search models, which are fetched once from Hugging Face.

- `~/.config/brotty/`: settings, the password's hash, the Telegram token
- `~/.local/state/brotty/`: pictures you sent, state
- `~/.local/share/brotty/`: the board, and what Diff needs to read jj repositories
- `~/.cache/brotty/search.db`: the search index, which can be deleted at any time
- `~/Projects/.worktrees/`: the copies lanes work in

## Changing it

`gateway/` is the server, in Python's standard library; `web/` the page, in React and TypeScript. [AGENTS.md](AGENTS.md) says how the parts
fit and how to check a change, for people and agents alike.

## License

[MIT](LICENSE)
