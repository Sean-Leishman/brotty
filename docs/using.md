# Using it

If something it needs isn't installed, the page leaves it out, such as the microphone, or tells you what's missing.

## The list

Everything that runs, by project. **Needs you** is on top: questions first, then work to review, then sessions that finished
and you haven't looked at.

A question with plain options is answered right there, but only if all of it was on Claude's screen. brotty checks that Claude is
still asking the same thing before it presses a key. When in doubt it presses nothing, and says so.

## A session

It has three views:

- **Chat:** the conversation. `/` lists the session's commands, and what you send while Claude works is queued. You can add pictures, and videos,
  which Claude gets as frames.
- **Claude:** its real screen, with keys.
- **Diff:** what it changed.

With voice installed, hold the microphone to talk. The words land in the message box for you to check, and are never sent by themselves.

## Diff

It shows what isn't committed, or else the last commit. Tap its name to pick other commits, or everything since main. It works in git
and [jj](https://github.com/jj-vcs/jj) repositories.

Tap a line to comment on it. **Send** gives Claude every comment it hasn't had, each with its code, and its answers appear below them.
Comments are kept by [tuicr](https://github.com/agavra/tuicr), a review tool for the terminal, so they need `tuicr` and `jq`.

## Search

It finds sessions and projects by name, then what was said in any conversation Claude Code still has, open or closed. `you:` `claude:` `in:`
`file:` `"exact words"` and `-without` narrow it. With search by meaning installed, what's close in meaning comes last.

## Several at once

`agent-lane new <name> claude "<task>"`, in a repository, starts a Claude in its own copy of it, with its own tmux window. That is a
**lane**. `agent-lane` alone asks for what it needs.

If it was a Claude that ran the command, it is the **orchestrator**, and its lanes are listed under it. To teach yours to split work up
that way, give it the skill:

    mkdir -p ~/.claude/skills && ln -s "$(uv tool dir)/brotty/share/brotty/skills/lanes" ~/.claude/skills/

## The agent board

Tasks for later, as cards: Queued → Running → Needs you → Review → Done. Add one with +, start it with ▶, and its card
follows the session. It's a Markdown file, so you can edit it yourself, and `brotty board` prints it.

## On a computer

Sessions open as panes, side by side. Press `C-a`, then:

| Key | Does |
|---|---|
| `e` | goes to the next session that needs you |
| `h` `j` `k` `l` `o` | moves between panes |
| `n` `p` | next and previous session |
| `z` | makes one pane fill the page, and back |
| `x` | closes the pane |
| `/` | searches |

## In tmux itself

To answer every session's questions without leaving the terminal, add this to your tmux settings (it needs fzf):

    bind A display-popup -E -w 90% -h 80% 'brotty board ask'
