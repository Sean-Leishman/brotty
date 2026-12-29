# brotty

Claude Code runs in a terminal. That works until you have a few of them going and walk away: one stops to ask you something, and waits
until you're back at the keyboard.

brotty shows Claude Code, Codex, OpenCode and Pi sessions in tmux. Answer questions, review diffs and
[continue a conversation in another agent](docs/using.md#switch-agents) from your phone.

| See what needs you | Talk to it | Check its work |
|---|---|---|
| <img src="docs/phone-list.png" width="240" alt="A list on a phone. Two sessions ask a question, with the possible answers as buttons."> | <img src="docs/phone-chat.png" width="240" alt="A session as a chat: what you asked, the steps Claude took, its answer, and a box to reply in."> | <img src="docs/phone-diff.png" width="240" alt="The changes Claude made to a file, with a comment on one of the lines, ready to send."> |
| Questions from every session, answered with a tap. | Each session is a chat. Its real screen is a tap away. | Comment on a line, and Claude gets it with the code. |

## How it works

<img src="docs/how-it-works.svg" alt="Your phone or laptop opens a web page. brotty, on your machine, reads the screens of the Claude Code sessions in tmux and types your answers into them.">

Your agents run in [tmux](https://github.com/tmux/tmux/wiki), on your own machine, with your own login.
tmux keeps them running when you close the terminal. brotty finds them, reads what they show, and types what you tell it to, as you would.

So you can start something at your desk, answer from the sofa, and carry on at your desk. If you stop brotty, your sessions don't notice.
There is no account to make.

## Several at once

A big job can be split. One Claude, the **orchestrator**, hands out the parts, and each part is a **lane**: another Claude with
its own copy of the code, so that they don't get in each other's way. brotty shows who works for whom.

<img src="docs/computer.png" alt="On a computer: every session in a list on the left, the orchestrator's chat in the middle, and the changes one of its lanes made on the right.">

On a computer, sessions open side by side.

## Try it

You need Linux with tmux, git, Python 3.11 or later, [uv](https://docs.astral.sh/uv/), Node 22 and a signed-in agent.
The examples below use Claude Code.

    git clone https://github.com/Sean-Leishman/brotty && cd brotty
    (cd web && npm ci && npm run build)
    uv tool install .
    brotty password     # choose one
    brotty

Open http://localhost:8765. Then start `claude` in a tmux window, and it appears.

## On your phone

**Whoever gets into brotty can run anything on your machine, as you.** So it can only be opened on that machine, until you decide how else.
It's an ordinary web page with a password, so whatever you'd use to reach a private page at home will do: a VPN, an SSH tunnel, or a web
server in front of it. [Setting it up](docs/setup.md#open-it-from-somewhere-else) has an example of each.

## More

- [Setting it up](docs/setup.md): keep it running, open it from elsewhere, alerts, more machines, settings
- [Using it](docs/using.md): everything the page can do, and the commands
- [Agents with their own desktop](docs/desktop-agents.md): an experiment, where you watch Claude use a browser
- [AGENTS.md](AGENTS.md): how the code fits together, if you want to change it

brotty is a personal tool made public, so expect it to change. [MIT license](LICENSE).
