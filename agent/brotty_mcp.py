"""brotty desktop tools: MCP server that lets headless Claude Code see and drive the
agent desktop container. Every call is logged; a hard step cap stops runaway loops."""
import json, os, subprocess, sys, time, urllib.request
from pathlib import Path
from mcp.server.fastmcp import FastMCP, Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gateway"))
import config, login, review

CONTAINER = os.environ.get("BROTTY_CONTAINER", "brotty-desktop")
AGENT = os.environ.get("BROTTY_AGENT", "brotty")
LIGHT = bool(os.environ.get("BROTTY_LIGHT"))  # no desktop: see run-container.sh light
MAX_STEPS = int(os.environ.get("BROTTY_MAX_STEPS", "60"))
RUN_DIR = Path(os.environ.get("BROTTY_RUN_DIR", "runs/adhoc"))
RUN_DIR.mkdir(parents=True, exist_ok=True)
LOG = RUN_DIR / "actions.jsonl"
mcp = FastMCP("brotty")
state = {"steps": 0}

def _x(*cmd: str) -> str:
    r = subprocess.run(["podman", "exec", CONTAINER, *cmd], capture_output=True, text=True, timeout=30)
    if r.returncode: raise RuntimeError(r.stderr.strip() or f"exit {r.returncode}")
    return r.stdout

def _step(tool: str, **args):
    state["steps"] += 1
    with LOG.open("a") as f:
        f.write(json.dumps({"t": time.time(), "step": state["steps"], "tool": tool, **args}) + "\n")
    if state["steps"] > MAX_STEPS:
        raise RuntimeError(f"Step cap ({MAX_STEPS}) reached. Stop now and report what you have.")

def _settle(): time.sleep(0.6)

@mcp.tool()
def screenshot() -> Image:
    """Capture the agent desktop (1280x800). Coordinates for other tools are in these pixels."""
    _step("screenshot")
    png = subprocess.run(["podman", "exec", CONTAINER, "import", "-window", "root", "png:-"],
                         capture_output=True, timeout=30).stdout
    (RUN_DIR / f"step{state['steps']:03d}.png").write_bytes(png)
    return Image(data=png, format="png")

@mcp.tool()
def click(x: int, y: int, button: str = "left", double: bool = False) -> str:
    """Click at pixel (x, y). button: left|middle|right."""
    _step("click", x=x, y=y, button=button, double=double)
    b = {"left": "1", "middle": "2", "right": "3"}[button]
    _x("xdotool", "mousemove", str(x), str(y), "click", *(["--repeat", "2"] if double else []), b)
    _settle(); return "ok"

@mcp.tool()
def type_text(text: str) -> str:
    """Type text into the focused field (no Enter; use key('Return'))."""
    _step("type_text", text=text)
    _x("xdotool", "type", "--delay", "15", "--", text); _settle(); return "ok"

@mcp.tool()
def key(combo: str) -> str:
    """Press a key or combo in xdotool syntax, e.g. Return, ctrl+l, ctrl+t, Escape, Page_Down."""
    _step("key", combo=combo)
    _x("xdotool", "key", "--", combo); _settle(); return "ok"

@mcp.tool()
def scroll(x: int, y: int, direction: str = "down", amount: int = 5) -> str:
    """Scroll at (x, y). direction: up|down."""
    _step("scroll", x=x, y=y, direction=direction, amount=amount)
    _x("xdotool", "mousemove", str(x), str(y), "click", "--repeat", str(amount), "4" if direction == "up" else "5")
    _settle(); return "ok"

@mcp.tool()
def say(line: str) -> str:
    """One short spoken sentence for the user watching the call: what you're doing or found.
    Call it whenever something meaningful happens. Keep it under ~15 words."""
    _step("say", line=line)
    return "said"

def _ask_user(action: str, summary: str) -> str:
    req = urllib.request.Request(f"http://127.0.0.1:{config.PORT}/approval/request", method="POST",
                                 data=json.dumps({"agent": AGENT, "action": action, "summary": summary}).encode(),
                                 headers={"X-Brotty": "1", "Content-Type": "application/json", "Cookie": login.cookie()})
    try:
        with urllib.request.urlopen(req, timeout=330) as r:
            return json.load(r)["decision"]
    except OSError:
        return "unreachable"


ALLOW = Path.home() / ".local/state/brotty/egress/allow.txt"  # read by the egress proxy
PUBLIC_SUFFIXES = {"com", "org", "net", "io", "dev", "app", "uk", "co.uk", "org.uk", "gov.uk",
                   "ac.uk", "me.uk", "ltd.uk", "plc.uk", "eu", "de", "fr", "us", "info", "co"}


@mcp.tool()
def request_site(site: str, reason: str) -> str:
    """Your desktop can only reach sites on an allowlist; others are refused (a blank or broken
    page, or a 403 from the proxy). Before visiting a new site, ask for it once by its main
    domain (e.g. "nationalrail.co.uk"); approval covers its subdomains, for good."""
    _step("request_site", site=site, reason=reason)
    host = site.lower().split("://")[-1].split("/")[0].split(":")[0].removeprefix("www.")
    if host.count(".") < 1 or host in PUBLIC_SUFFIXES or not all(host.split(".")):
        return f"Not a site: {host!r}. Ask for a specific domain like example.co.uk."
    rules = {l.strip() for l in ALLOW.read_text().splitlines()} if ALLOW.exists() else set()
    if any(host == r or host.endswith("." + r) for r in rules):
        return f"{host} is already allowed."
    decision = _ask_user(f"Let brotty reach {host}", f"{reason}\n\nApproving allows {host} and its subdomains from now on.")
    _step("site_decision", site=host, decision=decision)
    if decision != "approve":
        return f"DENIED: {host} stays blocked. Don't try to reach it another way."
    with ALLOW.open("a") as f:
        f.write(host + "\n")
    return f"Allowed: {host}. Reload the page if it was blocked."


@mcp.tool()
def request_approval(action: str, summary: str) -> str:
    """REQUIRED before any outward action: sending, submitting, buying, posting, deleting.
    `action` is a short label; `summary` says exactly what will happen (to whom, what, how much).
    Blocks until the user answers on their phone (up to 5 minutes)."""
    _step("request_approval", action=action, summary=summary)
    decision = _ask_user(action, summary)
    _step("approval_decision", action=action, decision=decision)
    if decision == "approve":
        return "APPROVED. Do exactly the action you described, nothing more."
    return {"deny": "DENIED by the user. Don't do it; say so and continue or stop.",
            "timeout": "DENIED: no answer within 5 minutes. Don't do it.",
            "stopped": "DENIED: the run was stopped.",
            }.get(decision, "DENIED: the approval channel isn't available. Don't do it.")

PROJECTS = Path.home() / "Projects"
SCRATCH = Path.home() / "brotty-scratch" / AGENT  # each agent its own workspaces
WS_NAME = "brotty" if AGENT == "brotty" else f"brotty-{AGENT}"  # shows as <name>@ in your jj log
# jj runs here, outside the Bash sandbox, because it writes the shared store in your repo.
# So only change-shaping commands pass; nothing that pushes, fetches or rewrites config.
JJ_ALLOWED = {"status", "st", "log", "diff", "show", "describe", "desc", "new", "commit",
              "squash", "edit", "abandon", "file", "evolog"}


def _project(name: str) -> Path:
    p = PROJECTS / name
    if "/" in name or name in ("", ".", "..") or not (p / ".git").is_dir():
        raise ValueError(f"{name!r} is not a git project directly under ~/Projects.")
    return p


def _jj(cwd: Path, *args: str) -> str:
    r = subprocess.run(["jj", "--no-pager", *args], cwd=cwd,
                       capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PATH": review.PATH, "JJ_EDITOR": "false"})  # no editor to hang on
    if r.returncode: raise RuntimeError(r.stderr.strip() or f"jj exit {r.returncode}")
    return (r.stdout + r.stderr).strip()


@mcp.tool()
def open_workspace(project: str) -> str:
    """Get your own jj workspace for a project in ~/Projects, at ~/brotty-scratch/<agent>/<project>.
    Edit files there (never in ~/Projects). Your changes appear in the user's `jj log`."""
    _step("open_workspace", project=project)
    repo, ws = _project(project), SCRATCH / project
    if not (repo / ".jj").exists():
        _jj(repo, "git", "init", "--colocate")
    if not ws.exists():
        SCRATCH.mkdir(parents=True, exist_ok=True)
        # On top of the user's current change, so their amendments rebase the agent's work.
        _jj(repo, "workspace", "add", "--name", WS_NAME, "--revision", "@", str(ws))
    return f"Workspace ready at {ws}. Describe your change with jj(project, ['describe', '-m', '...'])."


@mcp.tool()
def jj(project: str, args: list[str]) -> str:
    """Run jj in your workspace for a project. Allowed: status, log, diff, show, describe -m,
    new, commit -m, squash, edit, abandon, file, evolog. Pushing is the user's job."""
    _step("jj", project=project, args=args)
    _project(project)
    if not args or args[0] not in JJ_ALLOWED or any(a.startswith("--config") for a in args):
        raise ValueError(f"Not allowed: jj {' '.join(args)}. Allowed: {', '.join(sorted(JJ_ALLOWED))}.")
    ws = SCRATCH / project
    if not ws.exists():
        raise ValueError(f"No workspace yet; call open_workspace({project!r}) first.")
    return _jj(ws, *args)


if LIGHT:
    # No desktop and no host workspace: only the tools that make sense in a light container.
    for name in ("screenshot", "click", "type_text", "key", "scroll", "open_workspace", "jj"):
        mcp.remove_tool(name)

    @mcp.tool()
    def shell(command: str, timeout: int = 300) -> str:
        """Run a shell command in your container (sh -c), in /home/agent/work. Programs may run
        only from there. Network goes through the site allowlist (request_site to add one)."""
        _step("shell", command=command)
        r = subprocess.run(["podman", "exec", "-w", "/home/agent/work",
                            "-e", "HTTP_PROXY=http://127.0.0.1:3128", "-e", "HTTPS_PROXY=http://127.0.0.1:3128",
                            CONTAINER, "sh", "-c", command],
                           capture_output=True, text=True, timeout=min(timeout, 1800))
        out = (r.stdout + r.stderr)[-20000:]
        return f"exit {r.returncode}\n{out}"


if __name__ == "__main__":
    mcp.run()
