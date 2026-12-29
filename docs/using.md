# Using it

If something it needs isn't installed, the page leaves it out, such as the microphone, or tells you what's missing.

## The list

The **Inbox** groups approvals, questions, blockers, failures, reviews and finished sessions. Brotty uses the wording
of prompts and board notes to sort them. Open an item to check the original question or review.

**Session health** shows unreachable machines, conversations you can restore and working sessions with no terminal activity
for an hour. A quiet job may still be running. Tap its name to check.

**Projects** shows working, waiting and finished counts including agent lanes. Tap a project to see its sessions and cards.
You can start an agent there when the gateway knows the project's local directory.

Answer supported questions right in the list. brotty checks that the same agent is still asking the same question before
submitting an answer. For an unfamiliar menu, open the live screen and use the keys below it.

The list and session summary show the last model and effort reported by Claude, Codex, Pi or OpenCode. A new session
may need to finish a turn first. Unknown settings stay blank in the list.

**Sent** shows your latest message time in your device's time zone. **Working** counts from the recorded turn start
or, when unavailable, the latest request. In chat, **Worked for** gives the duration recorded by the agent.
**Elapsed** is the time between your message and the last reply when only timestamps are available. It can include waits.

## Missions, Review and Briefing

**Missions** starts an orchestrator in a local project. Give it a goal and pick the agents for orchestration and
worker lanes. Brotty asks the orchestrator to split the work, run up to three workers at once in separate checkouts,
track their cards and check the results. These are instructions to the agent. Watch the mission and answer prompts
as usual. Each agent uses its own provider's quota.

**Review** lists idle sessions with finished work first. Swipe across the header or use Next to change sessions.
Use Diff to leave feedback. **Review options** can load changed MP4, MOV or WebM clips up to 64 MB from the current
checkout. When Codex advertises a high-effort model, you can confirm sending the displayed patch to that model.
Findings stay in memory on the machine until its gateway restarts. Approving records the current commit locally.
Select the whole branch in a clean checkout and send pending comments first. You still merge the work yourself.

**Briefing** shows pending decisions and reviews, then the latest updates since 6 pm on the gateway's clock.
It includes indexed local conversations, even closed ones, and active remote sessions. Possible problems are
flagged by wording. Tap a report to read the conversation.

## Switch agents

Open **Session summary · Switch agent** for the latest request, update, edits and outstanding work. Choose **Continue in**
and the agent you want. After you confirm, brotty opens a new tmux window in the same directory, keeping the lane and
orchestrator. The original stays open. The new agent is asked to read the handoff, summarize it and wait for you.
The handoff includes the conversation, edited file names and any visible question. Only share it with a provider you trust.

**Usage · Switch agent** above the list shows [reported limits](setup.md#usage-reports) and can switch all identified local
sessions of one agent together. You can also leave them running until the limit resets.
After a restart, use **Restore** or **Restore all** under **Closed sessions** to reopen remembered conversations by ID.
Dismiss an entry to forget its location. Its transcript stays in search while the agent keeps it.

## A session

It has three views:

- **Chat** shows the conversation. Type `/` for commands. Attach pictures or videos, which arrive as paths to local files and frames.
  If brotty can't tell which transcript belongs to a pane, use its live screen. Switching and recovery need a known conversation ID.
- **Claude**, **Codex**, **OpenCode** or **Pi** shows its real screen, with keys.
- **Diff:** what it changed.

With voice installed, hold the microphone to talk. The words land in the message box for you to check, and are never sent by themselves.

## Diff

It shows what isn't committed, or else the last commit. Tap its name to pick other commits, or everything since main. It works in git
and [jj](https://github.com/jj-vcs/jj) repositories.

Tap a line to comment on it. **Send** gives the agent every unsent comment with its code.
Comments are kept by [tuicr](https://github.com/agavra/tuicr), a review tool for the terminal, so they need `tuicr` and `jq`.

## Search

It finds sessions and projects by name, then what was said in local conversations, open or closed. `you:` `claude:` `codex:` `opencode:` `pi:` `in:`
`file:` `"exact words"` and `-without` narrow it. With search by meaning installed, what's close in meaning comes last.

## Several at once

`agent-lane new <name> claude "<task>"`, in a repository, starts a Claude in its own copy of it, with its own tmux window. That is a
**lane**. Substitute `codex`, `opencode` or `pi` to use another agent. `agent-lane` alone asks for what it needs.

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
