"""Where things are on this server, from ~/.config/brotty/config.toml. The file is optional, and so is each line:

    projects = "~/Projects"     # each repository in this folder is a project
    port = 8765                 # the local port brotty listens on
    url = "https://brotty.example.com"  # where you open the page, for the links in alerts; Tailscale's address if left out
    machines = ["me@other-box"] # their Claude Code sessions are shown too; as you'd give them to ssh, which must need no password
    board = "~/notes/Agents.md" # the agent board, a Markdown file; ~/.local/share/brotty/board.md if left out
    project_list = "~/bin/projects --json"  # a command that says what the projects are instead (server.py, project_status)
    sso = "~/proxy/.env"        # for a reverse proxy that logs you in itself (server.py, ProxiedHandler)

    [lessons]                   # a Claude Code session that teaches, with a /teach command of yours
    tmux = "study:lessons"      # its tmux server and session
    start = "cd ~/notes && claude"  # what starts Claude in a shell there
"""
import os, sys
from pathlib import Path

FILE = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "brotty/config.toml"
_said = {}
if FILE.exists():
    import tomllib  # not in Python 3.10, which another machine may have; machines.py runs this there
    _said = tomllib.loads(FILE.read_text())
PROJECTS = Path(_said.get("projects", "~/Projects")).expanduser()
PROJECT_LIST = _said.get("project_list")
BOARD = Path(_said.get("board", "~/.local/share/brotty/board.md")).expanduser()
PORT = _said.get("port", 8765)
if type(PORT) is not int or not 1 <= PORT <= 65535:
    sys.exit(f"{FILE}: port must be an integer from 1 to 65535.")
URL = _said.get("url", "").rstrip("/")
MACHINES = _said.get("machines", [])
SSO = Path(_said["sso"]).expanduser() if "sso" in _said else None
LESSONS = _said.get("lessons")
# agent-lane and tuicr-popup: in the repo, or installed beside the `brotty` command
BIN = p if (p := Path(__file__).resolve().parent.parent / "bin").is_dir() else Path(sys.prefix) / "bin"
