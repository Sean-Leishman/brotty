# brotty

A web page for the Claude Code sessions running in tmux on a machine: README.md says what it does, for its users. This file is for
whoever changes it, person or agent.

## How it fits together

- `gateway/server.py` serves the page and does everything on the machine: finds the sessions (tmux, and Claude Code's own files in
  `~/.claude`), reads their screens and transcripts, and types into them. Standard library only, and it must run on Python 3.10: `machines.py`
  sends this code to other machines and runs it there.
- `gateway/board.py` is the agent board, and `tree`, which nests sessions as project → orchestrator → lanes. `review.py` is Diff, `search.py`
  search, `login.py` the password, and `config.py` everything a user can set.
- `web/src` is the page: `store.ts` holds what's shared and all that changes it, and each kind of pane has its own file.
- `bin/agent-lane` starts agents in their own copy of a repository; `skills/lanes` teaches Claude to use it.
- `agent/`, `desktop/`, `run.sh` and `gateway/egress.py` are the agents with their own desktop: docs/desktop-agents.md.

## Rules

- Before a key is pressed in a session, brotty checks that Claude Code is still running there and that its question is still the one the
  user was shown. When in doubt it presses nothing and says so.
- Nothing about one user's machine in the code: it's a setting in `config.py`, or a file in `~/.config/brotty/`.
- No dependency for the server.

## How to verify

- `python3 gateway/test_board.py`, `python3 gateway/test_review.py`, `python3 gateway/test_login.py`, `python3 gateway/test_machines.py` and `uv run --no-project --with faster-whisper python gateway/test_search.py` (plain `python3` skips the search by meaning) must each print `ok`, and `python3 bin/test_agent_lane.py` must end in `0 failed`.
- `python3 -m py_compile gateway/*.py agent/*.py` must be silent.
- `cd web && npm run build` must pass (it checks the types first). A gateway that runs from the same folder serves the new page at once.
- After a build, `uv run --no-project --with playwright==1.66.1 python gateway/test_page.py` must print `ok`: the page in Safari's engine, the gateway, tmux and a stand-in for Claude, here and on another machine (half a minute; podman fetches 2 GB the first time). Run it with `--real` too when Claude Code was updated, or when brotty reads something new off its screen. If only that fails, Claude's screen changed: fix what reads it, and make `gateway/standin_claude.py` draw the new one.
- A test sets `HOME` before it imports anything from `gateway/`, whose modules read where things are as they're imported. Otherwise it runs on your real board and settings.
- Any test that starts tmux must use `tmux -f /dev/null`: with your own configuration, a plugin may restore your saved sessions in it, and start every Claude again.
- Changes to the desktop image, the egress proxy or `run.sh` have no automated check: rebuild (`podman build -t localhost/brotty-desktop desktop`), start it (`desktop/run-container.sh`) and run a small task (`./run.sh "<task>"`), then read `runs/<name>/stream.jsonl`. Say which of these you ran.
