"""brotty gateway: serves the phone page, and for each agent its live screen, terminal,
captions (SSE), approvals, replays and take-over; starts/stops agent runs and agent containers.
Binds to localhost; reach it through `tailscale serve`, or through any HTTPS proxy with a password set (login.py)."""
import functools, gzip, hashlib, hmac, html, http.client, importlib.util, json, os, re, secrets, shlex, shutil, signal, socket, subprocess, sys, tempfile, threading, time, uuid
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

import board, providers, config, login, machines, review, search

REPO = Path(__file__).resolve().parent.parent
RUNS = REPO / "runs"
# The page, built from web/ by `npm run build`; read on each request, so a build is live at once. The package has its own copy.
DIST = p if (p := Path(__file__).parent / "page").exists() else REPO / "web/dist"
MAIN = "brotty"      # the first agent; its container keeps the original name
MAX_AGENTS = 3       # desktop containers the box can hold comfortably (15 GB RAM)
DAILY_CAP_USD = 10.0
APPROVAL_TIMEOUT_S = 300
# Traffic from the desktop container reaches `tailscale serve` from the box's own address,
# so commands are only taken from the user's other devices.
SELF_IP, PAGE_URL = "", config.URL or f"http://localhost:{config.PORT}"
TAILSCALE = shutil.which("tailscale") is not None
if TAILSCALE:
    SELF_IP = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True).stdout.strip()
    if SELF_IP:
        PAGE_URL = config.URL or "https://" + json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True,
                                                         text=True).stdout)["Self"]["DNSName"].rstrip(".")
    elif not login.stored():
        sys.exit("Tailscale is installed but isn't up. Start it, or set a password with `brotty password`.")
# What each agent's Claude Code is doing, for the read-only terminal on its desktop. Outside
# ~/brotty-scratch so an agent can't write to it; mounted read-only into its container.
CONSOLES = Path.home() / ".local/state/brotty/console"
# The Telegram bot for alerts (BOT_TOKEN, CHAT_ID). Mode 600; written by scripts/telegram-setup.sh, never printed.
BOT_ENV = Path.home() / ".config/brotty/telegram.env"
SETTINGS = Path.home() / ".local/state/brotty/settings.json"
ALERTS_PER_HOUR = 20
PROXY_PORT = 8766  # see ProxiedHandler
# Photos sent from the phone to a session; outside ~/brotty-scratch so agents can't swap them.
UPLOADS = Path.home() / ".local/state/brotty/uploads"
# What this server has beyond tmux, git and Claude Code. The page leaves out the rest.
DESKTOPS = (REPO / "desktop").is_dir() and shutil.which("podman") is not None  # not in the package
VOICE = importlib.util.find_spec("faster_whisper") is not None
IMAGE_MAGIC = {b"\xff\xd8\xff": "jpg", b"\x89PNG": "png", b"GIF8": "gif", b"RIFF": "webp"}
# Fresh agents: one new desktop container per conversation. End stops it (frees its RAM, keeps
# its files and session, so a message carries on); it's deleted FRESH_KEEP_S after it ended.
# Their name and end time live here, since a container's labels can't change after creation.
FRESH = Path.home() / ".local/state/brotty/fresh.json"
FRESH_KEEP_S = 24 * 3600

events, cond = [], threading.Condition()  # append-only event list; SSE clients follow by index
agents, agents_lock = {}, threading.Lock()  # id -> agent dict (see new_agent)
# small.en for what gets sent; base.en for the live words while you're still talking (fast enough
# to re-run on the growing recording about once a second).
whisper = {name: {"model": None, "lock": threading.Lock()} for name in ("small.en", "base.en")}
approvals = {}  # id -> {"agent", "action", "summary", "done": Event, "decision"}
viewers = {"n": 0, "lock": threading.Lock()}  # open brotty pages


def emit(kind, **data):
    with cond:
        events.append({"kind": kind, **data})
        cond.notify_all()


def container_of(aid):
    return "brotty-desktop" if aid == MAIN else f"brotty-desktop-{aid}"


def new_agent(aid, name):
    return {"id": aid, "name": name, "container": container_of(aid), "proc": None, "session": None,
            "fresh": False, "light": False, "ended": None, "state": "idle", "task": "", "last": "", "lock": threading.Lock(),
            "screen": {"jpg": b"", "at": 0.0, "lock": threading.Lock()}}


def load_fresh():
    try:
        return json.loads(FRESH.read_text())
    except (OSError, ValueError):
        return {}


def save_fresh():
    with agents_lock:
        data = {a["id"]: {"name": a["name"], "ended": a["ended"], "session": a["session"]}
                for a in agents.values() if a["fresh"]}
    FRESH.parent.mkdir(parents=True, exist_ok=True)
    FRESH.write_text(json.dumps(data))


def discover_agents():
    """Agents are their containers: rebuild the list from podman labels after a restart."""
    out = subprocess.run(["podman", "ps", "-a", "--filter", "label=brotty.agent", "--format", "json"],
                         capture_output=True, text=True).stdout
    listed = json.loads(out or "[]")
    found = {c["Labels"]["brotty.agent"]: c["Labels"].get("brotty.name", "") for c in listed}
    light = {c["Labels"]["brotty.agent"] for c in listed if c["Labels"].get("brotty.light")}
    found.setdefault(MAIN, MAIN)
    fresh = load_fresh()
    for aid, name in found.items():
        ag = new_agent(aid, name or aid)
        ag["light"] = aid in light
        if aid in fresh:
            ag.update(fresh=True, name=fresh[aid]["name"], ended=fresh[aid]["ended"],
                      session=fresh[aid].get("session"))
        if ag["ended"]:
            ag["state"] = "ended"  # stays stopped until a message carries it on
        else:
            subprocess.run(["podman", "start", container_of(aid)], capture_output=True)
        agents[aid] = ag


def create_agent(name, fresh=False, light=False):
    aid = "a" + secrets.token_hex(2)
    r = subprocess.run([str(REPO / "desktop" / "run-container.sh"), aid, name, *(["light"] if light else [])],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-300:])
    with agents_lock:
        agents[aid] = new_agent(aid, name)
        agents[aid].update(fresh=fresh, light=light)
    if fresh:
        save_fresh()
    emit("agents")
    return aid


def running_agents():
    with agents_lock:
        return sum(1 for a in agents.values() if not a["ended"])


def end_fresh(ag):
    """End a fresh agent's conversation: its container stops, and is deleted FRESH_KEEP_S later."""
    stop_run(ag)
    ag["ended"] = time.time()
    subprocess.run(["podman", "stop", "-t", "5", ag["container"]], capture_output=True)
    save_fresh()
    set_state(ag, "ended")


def revive_fresh(ag):
    """A message to an ended fresh agent: start its container again and carry on its session."""
    if running_agents() >= MAX_AGENTS:
        raise RuntimeError(f"At most {MAX_AGENTS} agents running at once: end one first.")
    subprocess.run(["podman", "start", ag["container"]], capture_output=True)
    for _ in range(0 if ag["light"] else 20):  # the desktop's X server takes a moment
        if subprocess.run(["podman", "exec", ag["container"], "xdpyinfo"], capture_output=True).returncode == 0:
            break
        time.sleep(0.5)
    ag["ended"] = None
    save_fresh()


def reap_fresh():
    while True:
        with agents_lock:
            old = [a for a in agents.values() if a["ended"] and time.time() - a["ended"] > FRESH_KEEP_S]
        for ag in old:
            remove_agent(ag)
        time.sleep(600)


def remove_agent(ag):
    stop_run(ag)
    subprocess.run(["podman", "rm", "-f", ag["container"]], capture_output=True)
    subprocess.run(["podman", "volume", "rm", "-f", f"brotty-work-{ag['id']}"], capture_output=True)
    shutil.rmtree(CONSOLES / ag["id"], ignore_errors=True)
    with agents_lock:
        agents.pop(ag["id"], None)
    if ag["fresh"]:
        save_fresh()
    emit("agents")


def grab_screen(ag):
    # One capture per 400 ms however many viewers are polling.
    sc = ag["screen"]
    with sc["lock"]:
        if time.time() - sc["at"] > 0.4:
            r = subprocess.run(["podman", "exec", ag["container"], "import", "-window", "root",
                                "-quality", "60", "jpg:-"], capture_output=True, timeout=10)
            if r.returncode == 0:
                sc["jpg"], sc["at"] = r.stdout, time.time()
        return sc["jpg"]


def set_state(ag, state):
    ag["state"] = state
    emit("status", agent=ag["id"], state=state)


def read_stream(run_dir):
    p = run_dir / "stream.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


def spent_today():
    """Notional cost of today's runs (subscription usage, not a bill)."""
    total, today = 0.0, date.today()
    for s in RUNS.glob("*/stream.jsonl"):
        if date.fromtimestamp(s.stat().st_mtime) == today:
            total += sum(d.get("total_cost_usd", 0) for d in read_stream(s.parent) if d.get("type") == "result")
    return round(total, 2)


def console(ag, line):
    p = CONSOLES / ag["id"] / "live.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.write(line + "\n")


def console_tail(ag, n=40):
    p = CONSOLES / ag["id"] / "live.log"
    return "\n".join(p.read_text(errors="replace").splitlines()[-n:]) if p.exists() else ""


def console_entry(ag, d):
    """One stream-json event as Claude-Code-style terminal lines (ANSI: bold tools, dim results)."""
    content = d.get("message", {}).get("content")
    if d.get("type") == "assistant":
        for c in content:
            if c.get("type") == "text" and c["text"].strip():
                console(ag, re.sub(r"[*`]", "", c["text"]).strip())
            elif c.get("type") == "tool_use":
                name, i = c["name"].split("__")[-1], c["input"]
                if name == "say":
                    console(ag, f'\x1b[36m“{i.get("line", "")}”\x1b[0m')
                    continue
                arg = (i.get("command") or i.get("file_path") or i.get("url") or i.get("pattern")
                       or i.get("line") or short(i, 100))
                console(ag, f"\x1b[1m● {name}\x1b[0m {short(str(arg), 140)}")
    elif d.get("type") == "user" and isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_result":
                body = c.get("content")
                body = body if isinstance(body, str) else " ".join(
                    x.get("text", "") for x in (body or []) if isinstance(x, dict))
                if body == '{"result":"said"}':
                    continue
                colour = "\x1b[31m" if c.get("is_error") else "\x1b[2m"
                console(ag, f"  {colour}⎿ {short(readable(body).replace(chr(10), ' '), 150)}\x1b[0m")
    elif d.get("type") == "result":
        console(ag, f"\x1b[32m✓ done\x1b[0m \x1b[2m(${d.get('total_cost_usd', 0):.2f}, {d.get('num_turns', 0)} turns)\x1b[0m")


def follow(ag, proc, run_dir):
    """Turn a run's log files into caption events, and keep one screen frame per tool call."""
    actions = run_dir / "actions.jsonl"
    seen, got_session, tool_calls, shown = 0, False, 0, 0
    (run_dir / "frames").mkdir(parents=True, exist_ok=True)
    while True:
        done = proc.poll() is not None
        stream = read_stream(run_dir)
        for d in stream[shown:]:
            console_entry(ag, d)
        shown = len(stream)
        if not got_session:
            # Taken early so a message that interrupts this run resumes its context.
            sid = next((d["session_id"] for d in stream if d.get("session_id")), None)
            if sid:
                ag["session"], got_session = sid, True
        # A frame per tool *result*, so it shows the screen after the action, not before.
        done_calls = sum(1 for d in stream if d.get("type") == "user"
                         and isinstance(d["message"]["content"], list)
                         for c in d["message"]["content"] if c.get("type") == "tool_result")
        while tool_calls < done_calls:
            tool_calls += 1
            (run_dir / "frames" / f"{tool_calls:03d}.jpg").write_bytes(grab_screen(ag))
        if actions.exists():
            lines = actions.read_text().splitlines()
            for line in lines[seen:]:
                a = json.loads(line)
                if a["tool"] == "say":
                    ag["last"] = a["line"]
                    emit("say", agent=ag["id"], text=a["line"])
            seen = len(lines)
        if done:
            break
        time.sleep(0.3)
    result = next((d for d in reversed(read_stream(run_dir)) if d.get("type") == "result"), None)
    with ag["lock"]:
        current = ag["proc"] is proc
        if current:
            ag["proc"] = None
    emit("spend", today=spent_today(), cap=DAILY_CAP_USD)
    if not current or ag["ended"]:  # superseded by a newer message, or the conversation ended
        return
    if proc.returncode < 0:
        console(ag, "\x1b[33m■ stopped\x1b[0m")
        set_state(ag, "stopped")
    else:
        text = (result or {}).get("result", "The run ended without an answer.")
        ag["last"] = text.split("\n")[0][:200]
        if viewers["n"] == 0 and settings()["notify_done"]:
            telegram_send(f"✅ {ag['name']} finished\n{ag['last']}\n\n{PAGE_URL}")
        emit("result", agent=ag["id"], text=text)
        set_state(ag, "idle")


def stop_run(ag):
    with ag["lock"]:
        proc = ag["proc"]
    if proc and proc.poll() is None:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    for a in list(approvals.values()):  # nothing is left waiting on a run that's gone
        if a["agent"] == ag["id"]:
            decide(a, "stopped")


def start_run(ag, text):
    """New message: interrupt the agent's run in progress, then continue its session."""
    if ag["ended"]:
        try:
            revive_fresh(ag)
        except RuntimeError as e:
            emit("result", agent=ag["id"], text=str(e))
            return
    stop_run(ag)
    if ag["fresh"] and not ag["task"]:  # name a new conversation after its first message
        ag["name"] = " ".join(text.split()[:5])[:30] or ag["name"]
        save_fresh()
        emit("agents")
    ag["task"] = text
    emit("you", agent=ag["id"], text=text)
    spent = spent_today()
    if spent >= DAILY_CAP_USD:
        emit("result", agent=ag["id"], text=f"Today's cap is reached (${spent:.2f} of "
                                             f"${DAILY_CAP_USD:.0f}). brotty starts again tomorrow.")
        return
    name = time.strftime(f"{ag['id']}-%Y%m%d-%H%M%S")
    log = CONSOLES / ag["id"] / "live.log"
    if log.exists() and log.stat().st_size > 1_000_000:
        log.write_text("")  # keep the terminal's log small
    console(ag, f"\n\x1b[1;36m▶ {text}\x1b[0m")
    env = dict(os.environ, BROTTY_AGENT=ag["id"], BROTTY_CONTAINER=ag["container"])
    if ag["light"]:
        env["BROTTY_LIGHT"] = "1"
    if ag["session"]:
        env["BROTTY_RESUME"] = ag["session"]
    proc = subprocess.Popen([str(REPO / "run.sh"), text, name], cwd=REPO, env=env,
                            start_new_session=True, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    with ag["lock"]:
        ag["proc"] = proc
    set_state(ag, "running")
    threading.Thread(target=follow, args=(ag, proc, RUNS / name), daemon=True).start()


def decide(a, decision):
    if not a["done"].is_set():
        a["decision"] = decision
        a["done"].set()
        emit("approval-done", agent=a["agent"], id=a["id"], decision=decision)
        ag = agents.get(a["agent"])
        if ag and ag["state"] == "waiting":
            set_state(ag, "running")


def env_value(path, key):
    m = re.search(rf"{key}=[\"']?([^\"'\s]+)", path.read_text()) if path.exists() else None
    return m[1] if m else None


def alert_bot():
    token, chat = env_value(BOT_ENV, "BOT_TOKEN"), env_value(BOT_ENV, "CHAT_ID")
    return (token, chat) if token and chat else None


def settings():
    s = {"notify_needs": True, "notify_done": True}
    try:
        s.update(json.loads(SETTINGS.read_text()))
    except (OSError, ValueError):
        pass
    return s


sent_at = []  # times of recent alerts, for the hourly cap


def telegram_send(text):
    bot = alert_bot()
    if bot is None:
        return
    now = time.time()
    sent_at[:] = [t for t in sent_at if now - t < 3600]
    if len(sent_at) >= ALERTS_PER_HOUR:
        return print("telegram: hourly cap reached, alert dropped", flush=True)
    sent_at.append(now)
    token, chat = bot
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=15) as r:
            print("telegram:", json.load(r).get("ok"), flush=True)
    except urllib.error.HTTPError as e:  # Telegram's reason is safe to log; the URL holds the token
        print("telegram failed:", e.code, e.read()[:200].decode(errors="replace"), flush=True)
    except Exception as e:
        print("telegram failed:", type(e).__name__, flush=True)


def telegram_ping(who, action, summary):
    telegram_send(f"🟡 {who} needs your OK: {action}\n{summary}\n\nAnswer here: {PAGE_URL}")


def approval_event(a):
    ag = agents.get(a["agent"])
    return {"kind": "approval", "agent": a["agent"], "who": ag["name"] if ag else a["agent"],
            "id": a["id"], "action": a["action"], "summary": a["summary"]}


def wait_for_approval(aid, action, summary):
    a = {"id": secrets.token_hex(4), "agent": aid, "action": action, "summary": summary,
         "done": threading.Event(), "decision": None}
    approvals[a["id"]] = a
    ev = approval_event(a)
    emit(**ev)
    if aid in agents:
        set_state(agents[aid], "waiting")
    if viewers["n"] == 0:  # nobody is looking at brotty's page
        threading.Thread(target=telegram_ping, args=(ev["who"], action, summary), daemon=True).start()
    if not a["done"].wait(APPROVAL_TIMEOUT_S):
        decide(a, "timeout")
    del approvals[a["id"]]
    return a["decision"]


# --- the user's own Claude Code sessions in tmux --------------------------------------
# Viewing and typing into these is the user's remote control: they run unsandboxed, so every
# route here is limited to the user's devices, and nothing an agent does reaches them.

TMUX_DIR = Path(os.environ.get("TMUX_TMPDIR") or "/tmp") / f"tmux-{os.getuid()}"
SESSION_KEYS = {"Enter", "Escape", "Up", "Down", "Tab", "BTab", "C-c", "PPage", "NPage"}


def tmux(sock, *args, stdin=None):
    return subprocess.run(["tmux", "-L", sock, *args], input=stdin, capture_output=True, text=True, timeout=5)


def tmux_servers():
    """The tmux servers that are running. One that was killed leaves its socket behind, and only a running tmux command
    or a connection can tell: 92 dead ones made the page's list take half a second longer."""
    for p in sorted(TMUX_DIR.iterdir()) if TMUX_DIR.exists() else []:
        with socket.socket(socket.AF_UNIX) as s:
            try:
                s.connect(str(p))
            except OSError:
                continue
        yield p.name


def screens(sock, panes):
    """What each of these panes shows, from one tmux command: one each took a quarter of a second for 31 sessions."""
    cut = secrets.token_hex(8)
    asks = [("capture-pane", "-p", "-t", p, ";", "display-message", "-p", cut) for p in panes]
    got = tmux(sock, *(a for i, ask in enumerate(asks) for a in ((";",) if i else ()) + ask)).stdout.split(cut + "\n") if panes else []
    shown = dict(zip(panes, got[:-1]))  # tmux stops at a pane that has just closed, so the ones after it are asked for singly
    return {p: shown[p] if p in shown else tmux(sock, "capture-pane", "-p", "-t", p).stdout for p in panes}


CLAUDE_HOME = Path.home() / ".claude"


def transcript_path(cwd, session_id):
    return CLAUDE_HOME / "projects" / re.sub(r"[^A-Za-z0-9]", "-", cwd) / f"{session_id}.jsonl"


def transcript_messages(cwd, session_id, max_bytes=400_000, tools=False):
    """What you and Claude said, in order, from the end of a session's transcript (no results,
    reminders or command echoes; tool calls only with tools=True, one line each)."""
    p = transcript_path(cwd, session_id)
    if not p.exists():
        return []
    with p.open("rb") as f:
        if f.seek(max(0, p.stat().st_size - max_bytes)):
            f.readline()  # only the start of a truncated tail can be a partial record
        return parse_transcript([l.decode(errors="replace") for l in f if not unseen(l)], tools)


def edit_patch(call, result):
    """What an edit changed, in review.py's form of a diff; None if the transcript doesn't say (it failed, or was replayed)."""
    if not isinstance(result, dict) or "structuredPatch" not in result:
        return None
    if result.get("type") == "create":
        lines = call.get("content", "").removesuffix("\n").split("\n")
        return [{"old": 0, "new": 1, "at": "", "lines": ["+" + l for l in lines]}]
    return [{"old": h["oldStart"], "new": h["newStart"], "at": "", "lines": [l for l in h["lines"] if l[:1] in "+- "]} for h in result["structuredPatch"]]


def said(text):
    """What you typed, of a text filed as yours. Claude Code puts tags around what was pasted, as brotty does with a message, and
    files its own notes to Claude the same way. "" for one of those."""
    text = re.sub(r"</?pasted_content\b[^>]*>\n?", "", text).strip()
    return "" if text.startswith("<") else text


def parse_transcript(lines, tools, before=()):
    """`before` is what was parsed earlier: an edit's result can come long after the edit, once you've approved it."""
    out, edits = [], {m["edit"]["id"]: m["edit"] for m in before if "edit" in m}
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("subtype") == "turn_duration":
            finish_turn(out or before, "claude", d.get("durationMs"))
            continue
        at = d.get("timestamp")
        if d.get("isCompactSummary"):  # Claude Code's own summary when the context filled up, filed as a user message
            if tools:
                out.append({"role": "tool", "text": "Context compacted: Claude carries on from a summary of the above"})
            continue
        a = d.get("attachment") or {}
        if a.get("type") == "queued_command" and (a.get("origin") or {}).get("kind") == "human":  # you said it while Claude worked, and it took it in then
            d = {"type": "user", "message": {"content": a["prompt"]}}
        content = d.get("message", {}).get("content")
        if tools and d.get("type") == "assistant" and isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    i = c.get("input") or {}
                    what = next((str(i[k]) for k in ("description", "file_path", "command", "pattern", "url", "query", "prompt") if i.get(k)), "")
                    out.append({"role": "tool", "text": f"{c.get('name', '?')} · {' '.join(what.split())[:120]}".rstrip(" ·")})
                    if c.get("name") in ("Edit", "Write") and i.get("file_path"):
                        edits[c["id"]] = {"id": c["id"], "file": i["file_path"], "call": i, "hunks": None, "added": 0, "removed": 0}
                        out[-1].update(text=f"{c['name']} · {Path(i['file_path']).name}", edit=edits[c["id"]])
        if tools and d.get("type") == "user" and isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and (e := edits.get(c.get("tool_use_id"))) and e["hunks"] is None and (patch := edit_patch(e["call"], d.get("toolUseResult"))) is not None:
                    made = [l[0] for h in patch for l in h["lines"]]
                    e.update(call=None, hunks=patch, added=made.count("+"), removed=made.count("-"))
        texts = [content] if isinstance(content, str) else [
            c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
        if not (text := said("\n".join(t.strip() for t in texts if t and t.strip()))):
            continue
        if d.get("type") == "user" and not d.get("isMeta"):
            out.append({"role": "tool" if tools and text.startswith("[Request interrupted") else "you", "text": text, "at": at})
        elif d.get("type") == "assistant":
            out.append({"role": "claude", "text": text, "at": at, "model": d["message"].get("model"),
                        "effort": d.get("perTurnEffort") or d.get("effort")})
    return out


def finish_turn(messages, agent, duration):
    # Completion can arrive a poll after the reply it belongs to.
    if messages and messages[-1]["role"] == agent and isinstance(duration, (int, float)) and duration >= 0:
        messages[-1]["duration"] = duration


chat_cache = {}  # transcript path -> (bytes parsed, messages, Claude's queue, Codex turn start)
AT_ONCE = 20_000_000  # more than this is read in the background, while the chat shows its end
reading = set()  # the transcripts that's happening to


def unseen(line):
    """A tool's output, which the chat doesn't show, told from the raw line: that's nearly all of a big transcript (415 MB
    of 440), and parsing it took 7 s the first time a chat was opened."""
    return b'"type":"tool_result"' in line and b'"structuredPatch"' not in line and b'"type":"text"' not in line


def chat_messages(cwd, session_id):
    """The chat view's messages (tools included) from the whole transcript, not just its end: a
    session heavy with tool output can put a whole turn in the last megabyte. Each poll parses only
    what was added since the one before."""
    p = transcript_path(cwd, session_id)
    if not p.exists():
        return []
    if p not in reading and p.stat().st_size - chat_cache.get(p, (0,))[0] > AT_ONCE:
        reading.add(p)

        def all_of_it():
            try:
                read_chat(p)
            finally:
                reading.discard(p)
        threading.Thread(target=all_of_it, daemon=True).start()
    return transcript_messages(cwd, session_id, AT_ONCE, tools=True) if p in reading else read_chat(p)


def read_chat(p):
    is_codex = p.is_relative_to(providers.HOME / "sessions")
    done, msgs, queue, started = chat_cache.get(p, (0, [], [], None))
    size = p.stat().st_size
    if size < done:  # rewritten: start again
        done, msgs, queue, started = 0, [], [], None
    if size > done:
        new, queue = [], [*queue]
        with p.open("rb", buffering=1 << 20) as f:
            f.seek(done)
            for line in f:
                if not line.endswith(b"\n"):  # still being written: the next poll's
                    break
                done += len(line)
                if is_codex:
                    if any(tag in line for tag in (b'"task_started"', b'"task_complete"', b'"turn_aborted"')):
                        try:
                            event = json.loads(line)
                        except ValueError:
                            continue
                        if event.get("type") != "event_msg":
                            continue
                        payload = event["payload"]
                        if payload.get("type") == "task_started":
                            started = event.get("timestamp")
                        elif payload.get("type") in ("task_complete", "turn_aborted"):
                            finish_turn(new or msgs, "codex", payload.get("duration_ms"))
                            started = None
                    for m in providers.read(line):
                        if started and m["role"] == "you":
                            m["started"] = started  # a follow-up may be part of the same turn
                        new.append(m)
                elif b'"type":"queue-operation"' in line:
                    op = json.loads(line)
                    if op["operation"] == "enqueue":
                        queue.append(op.get("content") or "")
                    elif queue:
                        queue.pop(queue.index(op["content"]) if op.get("content") in queue else 0)
                elif not unseen(line):
                    new.append(line.decode(errors="replace"))
        msgs = msgs + (new if is_codex else parse_transcript(new, True, msgs))
        chat_cache[p] = (done, msgs, queue, started)
    return msgs


def agent_pane(sock, n):
    r = tmux(sock, "display-message", "-p", "-t", f"%{n}", "#{pane_current_command}\t#{pane_pid}\t#{pane_current_path}\t#{cursor_y}\t#{pane_title}")
    fields = r.stdout.rstrip("\n").split("\t", 4)
    if len(fields) == 5:
        agent, pid, cwd, cursor, title = fields
        agent, pid = providers.agent_process(agent, pid)
        if agent in providers.AGENTS[1:]:
            return agent, pid, cwd, int(cursor), title


def working(agent, title, screen):
    if agent == "pi":
        return re.search(r"^(?:─{1,3} ?| )[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏](?: |─|$)", screen, re.M)
    return "esc to interrupt" in screen.lower() or re.match(r"[\u2800-\u28ff] ", title)


def pane_session(sock, n):
    """shown_session of the Claude in a pane; None if the pane is gone."""
    r = tmux(sock, "display-message", "-p", "-t", f"%{n}", "#{pane_pid}\t#{pane_current_path}")
    if r.returncode != 0:
        return None
    ppid, path = r.stdout.rstrip("\n").split("\t")
    kids = subprocess.run(["pgrep", "-P", ppid, "-x", "claude"], capture_output=True, text=True).stdout.split()
    try:
        info = json.loads((CLAUDE_HOME / "sessions" / f"{kids[0] if kids else ppid}.json").read_text())
    except (OSError, ValueError):
        info = {}
    return shown_session(info, path)


def pane_chat(sock, n):
    if c := agent_pane(sock, n):
        agent, pid, cwd, _, title = c
        screen = tmux(sock, "capture-pane", "-p", "-t", f"%{n}").stdout
        return providers.conversation(agent, pid, cwd, title, screen, read_chat)[1]
    s = pane_session(sock, n)
    return s and chat_messages(*s)


def without_patch(m):
    """A chat message as the page polls it: how much an edit changed, but not the lines, which it asks for when you open one."""
    if "edit" not in m:
        return m
    e = m["edit"]
    return {"role": m["role"], "text": m["text"], **({"edit": {k: e[k] for k in ("id", "file", "added", "removed")}} if e["hunks"] is not None else {})}


def edit_shown(sock, n, id):
    """One edit's lines, and its file as the Diff view names it (None if it's outside the pane's checkout)."""
    e = next((m["edit"] for m in pane_chat(sock, n) or [] if m.get("edit", {}).get("id") == id and m["edit"]["hunks"] is not None), None)
    if not e:
        return None
    try:
        cwd = pane_folder(sock, n)
        path = str((Path(cwd) / e["file"]).resolve().relative_to(review.checkout(cwd)))
    except (RuntimeError, ValueError, TypeError):
        path = None
    cut = e["added"] + e["removed"] > review.MAX_FILE_LINES
    return {"path": path, "cut": cut, "hunks": [] if cut else e["hunks"]}


def transcript_tail(cwd, session_id):
    """Claude's last words (the "finished" alert quotes them)."""
    p = transcript_path(cwd, session_id)
    return last_words(cwd, session_id, p.stat().st_size) if p.exists() else {}


@functools.lru_cache(maxsize=256)
def last_words(cwd, session_id, size):  # `size`: read again only once there's more
    messages = transcript_messages(cwd, session_id)
    last = next((m for m in reversed(messages) if m["role"] == "claude"), {})
    # Tool output can push the request or the last actual model out of the short tail.
    if size > 400_000 and (last.get("model") == "<synthetic>" or not any(m["role"] == "you" for m in messages)):
        messages = transcript_messages(cwd, session_id, AT_ONCE)
        last = next((m for m in reversed(messages) if m["role"] == "claude"), {})
    last["sent"] = next((m.get("at") for m in reversed(messages) if m["role"] == "you"), None)
    if last.get("model") != "<synthetic>":
        return last
    prior = next((m for m in reversed(messages) if m.get("model") and m["model"] != "<synthetic>"), {})
    return {**last, "model": prior.get("model"), "effort": last.get("effort") or prior.get("effort")}


def shown_session(info, path):
    """(cwd, sessionId) of the conversation a Claude Code process is showing. One with a background job
    attached ("parkedJobId") shows the job's conversation, not the one its own record names, so its
    transcript is the job's. That comes back as (transcript folder, id): the folder name is already in
    the form transcript_messages turns a cwd into, and stays as it is."""
    if job := info.get("parkedJobId"):
        try:
            p = Path(json.loads((CLAUDE_HOME / "jobs" / job / "state.json").read_text())["linkScanPath"])
            return p.parent.name, p.stem
        except (OSError, ValueError, KeyError):
            pass
    return info.get("cwd", path), info.get("sessionId", "")


def unframe(screen):
    """The screen's lines cut at the left edge of Claude Code's side panel ("No changes this
    session"), when it's open. Its border is a "│" in the same column on most lines; left in, every
    line ends in it and a line like "Submit" no longer matches as a whole line."""
    lines = screen.splitlines()
    cols = {}
    for l in lines:
        for i, ch in enumerate(l):
            if ch == "│":
                cols[i] = cols.get(i, 0) + 1
    edge = max((c for c, k in cols.items() if k >= len(lines) / 2 and c > 20), default=None)
    return [(l[:edge] if edge is not None else l).rstrip() for l in lines]


CODES = re.compile(r"\x1b\[[0-9;]*m|\x1b\]8;.*?(?:\x1b\\|\x07)")  # what capture-pane -e adds: colours, and where links go
# Some questions have no numbers, such as whether to trust a new lane's folder.
UNNUMBERED = re.compile(r"^ *enter to (confirm|select)", re.I | re.M)


def unnumbered_menu(lines):
    """Such a question as screen_menu gives one, if its answers are plain lines, one of them with the ❯. They're numbered
    here, and move_to picks one."""
    end = next((i for i, l in enumerate(lines) if re.match(r" *enter to confirm", l, re.I)), None)
    at = next((i for i in range((end or 0) - 1, -1, -1) if re.match(r" *❯ \S", lines[i])), None)
    if at is None or any(lines[end + 1:]):  # the question is the last thing on the screen; Claude quoting one isn't
        return None
    col = lines[at].index("❯") + 2
    answer = lambda i: i >= 0 and lines[i][:col].strip() in ("", "❯") and lines[i][col:col + 1].strip() != ""
    first, last = at, at
    while answer(first - 1):
        first -= 1
    while answer(last + 1):
        last += 1
    top = next((i for i in range(first - 1, -1, -1) if re.match(r"[▔─━═]{10}", lines[i])), None)
    return top is not None and {"text": "\n".join(l.strip() for l in lines[top + 1:first] if l.strip()), "whole": True, "submit": None, "arrows": True,
                                "options": [{"n": str(n), "label": lines[i][col:], "checked": None, "other": False} for n, i in enumerate(range(first, last + 1), 1)]}


def arrow(sock, target, key):
    """Press ↑ or ↓ and wait until Claude has drawn it; whether it did. On a busy machine that takes a while, and pressed again
    before it, the ❯ ends up past the answer you picked."""
    cursor = lambda: [l for l in unframe(tmux(sock, "capture-pane", "-p", "-t", target).stdout) if re.match(r"\s*❯", l)]
    before, end = cursor(), time.time() + 5
    tmux(sock, "send-keys", "-t", target, key)
    while cursor() == before:
        if time.time() > end:
            return False
        time.sleep(0.05)
    return True


def move_to(sock, target, label):
    """Put the ❯ on the answer that says `label`; whether it got there."""
    for _ in range(15):
        lines = unframe(tmux(sock, "capture-pane", "-p", "-t", target).stdout)
        cur = next((i for i in range(len(lines) - 1, -1, -1) if re.match(r" *❯ ", lines[i])), None)
        at = next((i for i in range(len(lines) - 1, -1, -1) if re.fullmatch(rf" *(❯ )? *{re.escape(label)}", lines[i])), None)
        if at is None or cur is None or at == cur:
            return at is not None and at == cur
        if not arrow(sock, target, "Up" if cur > at else "Down"):
            break
    return False


def screen_menu(screen):
    """A menu Claude Code is showing (a permission prompt, a picker): its heading and numbered
    options, which a digit picks. The selected option carries the screen's last ❯, and the rest are numbered on from it in
    its column. Any other numbered line is the question's, the command's, Claude's or yours: as a button it would give the
    answer that has its number. "whole" says the question's top edge was on the screen
    too: a long command scrolls off it, and then nobody should be offered a Yes to the part that shows."""
    lines = [l.rstrip() for l in unframe(screen)]
    cur = next((i for i in range(len(lines) - 1, -1, -1) if re.match(r"\s*❯", lines[i])), 0)
    runs = []
    for i, l in enumerate(lines):
        if m := re.match(r" *(❯ *)?(\d+)\.\s+(\S.*)", l):  # the input box has a no-break space after its ❯
            run = next((r for r in reversed(runs) if r[-1][1].start(2) == m.start(2) and int(r[-1][1][2]) == int(m[2]) - 1), None)
            run.append((i, m)) if run else runs.append([(i, m)])
    # A checklist (a multi-select question): "[ ]"/"[✔]" options, where a digit only ticks, and a
    # "Submit" line below them ("Next" when more questions follow), which may hold the ❯ instead.
    is_submit = lambda l: re.fullmatch(r"\s*(❯\s*)?(Submit|Next)", l)
    opts = next((r for r in reversed(runs) if any(i == cur for i, _ in r) or (is_submit(lines[cur]) and r[0][1][3][0] == "[")), None)
    if not opts:
        return unnumbered_menu(lines) or None
    submit = next((l for l in lines[opts[-1][0]:] if is_submit(l)), None)
    first = opts[0][0]
    above = range(first - 1, -1, -1)
    edge = next((i for i in above if re.match(r"[▔─━═]{10}", lines[i])), None)  # flush left: an indented rule is the plan's or the command's
    # Without its top edge, start at the dashed line under the command: the reason and the question.
    top = edge if edge is not None else next((i for i in above if re.match(r"\s*╌{10}", lines[i])), first - 1)
    options = []
    for _, m in opts:
        head = re.split(r"\s{2,}", m[3])[0]
        box = re.match(r"\[(.)\]\s*(.*)", head)
        label = box[2] if box else head.strip(" ✔")
        options.append({"n": m[2], "label": label, "checked": box[1] != " " if box else None,
                        "other": label == "Type something else"})  # becomes a text field when picked
    text = (re.sub(r"^│\s?", "", l.strip()).strip() for l in lines[top + 1:first] if not re.match(r"\s*[╌─]{10}", l))  # the question sits in a "│" quote
    return {"text": "\n".join(t for t in text if t), "options": options, "whole": edge is not None,
            "submit": submit.replace("❯", "").strip() if submit else None}


def asked_command(screen, session):
    """The whole of a command that only ends on the screen. Claude Code writes a call to its transcript before it asks about it,
    so it's the one unanswered call that ends in what the screen shows. None if there isn't exactly one: a subagent's calls
    aren't there, say."""
    lines = unframe(screen)
    end = max((i for i, l in enumerate(lines) if re.match(r"\s*╌{10}", l)), default=0)
    top = next((i for i in range(end - 1, -1, -1) if not re.match(r"\s*│", lines[i])), -1)
    squash = lambda s: re.sub(r"\s+", "", s)  # the screen wraps long lines
    shown = squash("".join(l.strip()[1:] for l in lines[top + 1:end]))
    p, calls = transcript_path(*session), {}
    if not shown or not p.exists():
        return None
    with p.open("rb") as f:
        f.seek(max(0, p.stat().st_size - 2_000_000))
        for line in f.read().decode(errors="replace").splitlines():
            if '"tool_use' not in line:  # nor "tool_use_id", which a result has
                continue
            try:
                content = json.loads(line)["message"]["content"]
            except (ValueError, KeyError, TypeError):
                continue
            for c in content if isinstance(content, list) else []:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use" and isinstance(c["input"].get("command"), str):
                    calls[c["id"]] = "\n".join(filter(None, [f"{c['name']} command", c["input"].get("description"), c["input"]["command"]]))
                calls.pop(c.get("tool_use_id"), None)
    asked = [c for c in calls.values() if squash(c).endswith(shown)]
    return asked[0] if len(asked) == 1 else None


def full_menu(screen, session):
    """screen_menu, with all of a command that's too long for the screen. `session` gives (cwd, id), if it's needed."""
    menu = screen_menu(screen)
    if menu and not menu["whole"] and (s := session()) and (command := asked_command(screen, s)):
        menu.update(text=f"{command}\n\n{menu['text']}", whole=True)
    return menu


def same_question(a, b):
    """Whether two readings of Claude's screen are one question with the same answers. A window's width can change between
    showing you a question and your answer (a phone looking at it narrows it), which wraps the words elsewhere and can cut a
    label short, so not simply a == b."""
    flat = lambda t: re.sub(r"\s", "", t)
    alike = lambda x, y: flat(x["label"]).startswith(flat(y["label"])) or flat(y["label"]).startswith(flat(x["label"]))
    fixed = lambda m: (flat(m["text"]), m["submit"], [(o["n"], o["checked"], o["other"]) for o in m["options"]])
    return bool(a and b) and fixed(a) == fixed(b) and all(map(alike, a["options"], b["options"]))


def screen_input(screen):
    """What Claude Code's own screen holds that the transcript doesn't: what's in its input box (typed at the desk, or recalled with
    ↑/↓, when the rule above says "History 2/4"), and the mode ("⏵⏵ auto mode on"). Takes the screen
    with its colours (capture-pane -e): a dimmed input line is a placeholder hint, not text."""
    raw = screen.splitlines()
    lines = [CODES.sub("", l).rstrip() for l in raw]
    screen = "\n".join(lines)
    draft = None
    box = next((i for i in range(len(lines) - 1, -1, -1) if re.match(r"[❯!](\xa0|$)", lines[i])), None)  # ! in shell mode
    if box is not None:
        end = next((i for i in range(box + 1, len(lines)) if re.match(r"\s*─{10}", lines[i])), len(lines))
        text = " ".join(l.strip() for l in [lines[box][2:]] + lines[box + 1:end]).strip()
        if text and lines[box][0] == "!" and not text.startswith("!"):  # shell mode: show it as you'd type it
            text = "!" + text
        hist = re.search(r"History \d+/\d+", lines[box - 1]) if box else None
        draft = {"text": text, "history": hist[0] if hist else None} if text and "\x1b[2m" not in raw[box] else None
    mode = re.search(r"[⏵⏸]+\s+([a-z ]+?) on\b", screen)
    mode = mode[1].replace(" mode", "").replace("accept edits", "edits").replace("bypass permissions", "bypass") if mode \
        else "default" if "for shortcuts" in screen else None
    return {"draft": draft, "mode": mode}


# --- slash commands, for the chat box's autocomplete ---------------------------------------
# Claude Code's own commands, plus every skill and command file the session can see: yours,
# the project's (from the session's cwd) and each installed plugin's (as plugin:name).
BUILTIN_COMMANDS = {
    "add-dir": "Add a working directory", "agents": "Manage subagents", "clear": "Clear the conversation",
    "compact": "Summarise the conversation to free context", "config": "Open settings", "context": "Show context usage",
    "cost": "Show session cost", "doctor": "Check the installation", "exit": "Quit Claude Code",
    "export": "Export the conversation", "help": "List commands", "hooks": "Manage hooks",
    "init": "Write a CLAUDE.md for this project", "mcp": "Manage MCP servers", "memory": "Edit memory files",
    "model": "Switch model", "permissions": "Manage permissions", "plugin": "Manage plugins",
    "resume": "Resume an earlier session", "rewind": "Rewind the conversation or code", "status": "Show status",
    "usage": "Show plan usage",
}


def _describe(md):
    try:
        head = md.read_text(errors="replace")[:4000]
    except OSError:
        return ""
    m = re.match(r"---\n(.*?)\n---", head, re.S)
    d = re.search(r"^description:\s*(.+)$", m[1], re.M) if m else None
    return d[1].strip().strip("'\"")[:140] if d else ""


def _commands_in(root, prefix=""):
    out = {}
    for md in sorted((root / "commands").rglob("*.md")) if (root / "commands").is_dir() else []:
        name = ":".join(md.relative_to(root / "commands").with_suffix("").parts)
        out[prefix + name] = _describe(md)
    for md in sorted((root / "skills").glob("*/SKILL.md")) if (root / "skills").is_dir() else []:
        out[prefix + md.parent.name] = _describe(md)
    return out


def slash_commands(cwd=""):
    found = dict(BUILTIN_COMMANDS)
    found.update(_commands_in(CLAUDE_HOME))
    try:
        plugins = json.loads((CLAUDE_HOME / "plugins" / "installed_plugins.json").read_text())["plugins"]
    except (OSError, ValueError, KeyError):
        plugins = {}
    for key, installs in plugins.items():
        if installs:
            found.update(_commands_in(Path(installs[0]["installPath"]), key.split("@")[0] + ":"))
    if cwd and Path(cwd).is_dir() and Path(cwd).resolve() != Path.home().resolve():
        found.update(_commands_in(Path(cwd) / ".claude"))
    return [{"name": n, "desc": d} for n, d in sorted(found.items())]


def claude_panes():
    """Live coding agents, their conversations and any question waiting on screen."""
    by_pid = {}
    for f in (CLAUDE_HOME / "sessions").glob("*.json"):
        try:
            d = json.loads(f.read_text())
            by_pid[d["pid"]] = d
        except (ValueError, KeyError):
            continue
    # One ps for every pane: a pgrep each took 1.3 s with 30 sessions open.
    child = {ppid: int(pid) for pid, ppid in (l.split() for l in subprocess.run(
        ["ps", "-C", "claude", "-o", "pid=,ppid="], capture_output=True, text=True).stdout.splitlines())}
    panes = []
    for sock in tmux_servers():
        out = tmux(sock, "list-panes", "-a", "-F", "\t".join([
            "#{pane_id}", "#{session_name}:#{window_index}", "#{pane_current_command}", "#{pane_current_path}",
            "#{pane_pid}", "#{pane_title}", "#{window_activity}", "#{@meta}", "#{@by}", "#{@brotty_done}", "#{@brotty_goal}"])).stdout
        rows = []
        for line in out.splitlines():
            r = line.split("\t")
            r[2], r[4] = providers.agent_process(r[2], r[4])
            if r[2] in providers.AGENTS:
                rows.append(r)
        shown = screens(sock, [r[0] for r in rows])
        for pane, where, command, path, ppid, title, activity, meta, by, done, goal in rows:
            screen = shown[pane]
            if command != "claude":
                info, cwd, menu = {}, path, providers.menu(command, screen)
                sid, messages = providers.conversation(command, ppid, path, title, screen, read_chat)
                request = next((m for m in reversed(messages) if m["role"] == "you"), {})
                sent, started = request.get("at"), request.get("started")
                last = next((m for m in reversed(messages) if m["role"] == command), {})
                if title == socket.gethostname() or re.match(r"(?:\S*/)?(?:codex|pi|opencode)(?:\s|$)", title):
                    title = ""
                title = title.removeprefix("OC | ").removeprefix("π - ")
                waiting = menu or "Action Required" in title
                question = menu["text"] if menu else "Check the terminal." if waiting else None
                busy = working(command, title, screen)
            else:
                info = by_pid.get(child.get(ppid, int(ppid)), {})
                cwd, sid = shown_session(info, path)
                last = transcript_tail(cwd, sid)
                sent, started = last.get("sent"), None
                menu = full_menu(screen, lambda: (cwd, sid))
                waiting = menu or UNNUMBERED.search(screen)
                question = next((l.strip() for l in screen.splitlines() if "Do you want to" in l), None) if waiting else None
                busy = "esc to interrupt" in screen or info.get("status") == "busy"
            state = "needs you" if waiting else "working" if busy else "idle"
            model, effort = last.get("model"), last.get("effort")
            if command == "codex":
                model, effort = providers.codex_settings(sid, screen)
                # A shared Codex daemon can leave a pane without an identifiable transcript.
                if state == "working" and not started and (clock := re.search(
                        r"\((?:(\d{1,5})h )?(?:(\d{1,2})m )?(\d{1,2})s [•·] esc to interrupt\)", screen)):
                    hours, minutes, seconds = map(int, clock.groups("0"))
                    elapsed = timedelta(hours=hours, minutes=minutes, seconds=seconds)
                    started = (datetime.now(timezone.utc) - elapsed).isoformat(timespec="seconds")
            elif command == "opencode":
                model, effort = model or request.get("model"), effort or request.get("effort")
            clean_title = re.sub(r"^[^\w(\[]+", "", title).strip()
            panes.append({
                "sock": sock, "n": pane[1:], "where": where, "path": path, "provider": command,
                "cwd": cwd, "session": sid, "chat": info.get("sessionId"), "meta": meta, "by": by,
                "title": clean_title if clean_title and "@" not in clean_title else info.get("name", Path(path).name),
                "state": state, "question": question, "menu": menu,
                "sent": sent, "started": (started or sent) if state == "working" else None, "duration": last.get("duration"),
                "done": bool(done) and state == "idle", "lesson": command == "claude" and sock == LEARN_SOCK and where.startswith(LEARN_SESSION + ":"),
                "model": model, "effort": effort, "brotty_goal": goal, "active": int(activity), "claude": last.get("text")})
    # tmux order, the same as the tabs in a session: the default server first, then by
    # session:window, numbers compared as numbers (so window 10 comes after 9).
    def tmux_order(p):
        return (p["sock"] != "default", p["sock"],
                [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p["where"])], int(p["n"]))
    return sorted(panes, key=tmux_order)


# --- learning: a session that teaches, with /teach ---------------------------------------
LEARN_SOCK, _, LEARN_SESSION = config.LESSONS["tmux"].partition(":") if config.LESSONS else ("", "", "")


def learn_pane():
    return next((p for p in claude_panes() if p["lesson"]), None)


def start_lesson(topic):
    """`/teach <topic>` in that session, starting Claude there if it isn't running."""
    t = f"{LEARN_SESSION}:claude"
    if tmux(LEARN_SOCK, "has-session", "-t", LEARN_SESSION).returncode:
        tmux(LEARN_SOCK, "new-session", "-d", "-s", LEARN_SESSION, "-n", "claude")
        time.sleep(1.5)  # let the new shell reach its prompt before typing
    elif tmux(LEARN_SOCK, "list-windows", "-t", LEARN_SESSION, "-F", "#W").stdout.split().count("claude") == 0:
        tmux(LEARN_SOCK, "new-window", "-d", "-t", LEARN_SESSION, "-n", "claude")
        time.sleep(1.5)
    pane = tmux(LEARN_SOCK, "display-message", "-p", "-t", t, "#{pane_id}").stdout.strip()
    if not pane_is_claude(LEARN_SOCK, pane[1:]):
        cmd = tmux(LEARN_SOCK, "display-message", "-p", "-t", pane, "#{pane_current_command}").stdout.strip()
        if cmd not in ("bash", "zsh", "sh", "fish"):
            raise RuntimeError(f"The lesson's window is running {cmd!r}, not a shell or Claude.")
        tmux(LEARN_SOCK, "send-keys", "-t", pane, "-l", config.LESSONS["start"])
        tmux(LEARN_SOCK, "send-keys", "-t", pane, "Enter")
        for _ in range(60):
            if pane_is_claude(LEARN_SOCK, pane[1:]):
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Claude didn't start in the lesson's session.")
        time.sleep(4)  # its screen is still drawing; text typed now can be lost
    tmux(LEARN_SOCK, "send-keys", "-t", pane, "-l", f"/teach {topic}")
    time.sleep(0.3)
    tmux(LEARN_SOCK, "send-keys", "-t", pane, "Enter")


# --- projects, each joined to its tmux session -------------------------------------------
# A project is a repository in the projects folder, or whatever the user's own command says is one. Its tmux session is named the
# way tmux-sessionizer does it, so the phone and the terminal show the same thing.
projects_read = {"at": 0.0, "list": []}


def project_status():
    """[{name, dir, session, next}] with, from a `project_list` command, whatever else it knows for the project's notes: overview,
    last and last_date (where it was left), next and next_date, stale (a warning), and notes, the folder to point an agent to.
    What the command says is kept for a minute: it may read a lot, and an open page asks every 2 s."""
    if not config.PROJECT_LIST:
        return [{"name": d.name, "dir": str(d), "session": d.name.replace(".", "_"), "next": []}
                for d in sorted(config.PROJECTS.glob("*/")) if (d / ".git").exists() or (d / ".jj").exists()]
    if time.time() - projects_read["at"] > 60:
        r = subprocess.run([os.path.expanduser(a) for a in shlex.split(config.PROJECT_LIST)], capture_output=True, text=True, timeout=20)
        projects_read.update(at=time.time(), list=json.loads(r.stdout or "[]"))
    return projects_read["list"]


def project(name):
    st = next((s for s in project_status() if s["name"] == name), None)
    if not st:
        raise RuntimeError(f"No project called {name!r}.")
    return st


def outside(sock="default"):
    """What to put before a command that may start tmux itself: tmux must not be part of this service, or a restart would end
    every session."""
    if tmux(sock, "list-sessions").returncode and shutil.which("systemd-run"):
        return ["systemd-run", "--user", "--scope", "--quiet"]
    return []


def new_window(session, cwd, command, name=None):
    """Type `command` into a new window of the tmux session, created if needed; its pane number."""
    target = ["-s", session] if tmux("default", "has-session", "-t", f"={session}").returncode else ["-t", f"={session}:"]
    make = ["new-session" if target[0] == "-s" else "new-window", "-d", "-P", "-F", "#{pane_id}", *target,
            "-c", str(cwd), *(["-n", name] if name else [])]
    r = subprocess.run([*outside(), "tmux", "-L", "default", *make], capture_output=True, text=True, timeout=10)
    pane = r.stdout.strip()
    if r.returncode or not pane:
        raise RuntimeError(r.stderr.strip() or "tmux didn't make a window.")
    time.sleep(1.5)  # let the new shell reach its prompt before typing
    tmux("default", "send-keys", "-t", pane, "-l", command)
    tmux("default", "send-keys", "-t", pane, "Enter")
    return pane[1:]


def start_lane(st, lane, prompt):
    """Start Claude on `prompt` in a copy of the repo of its own; its pane number and the copy's folder."""
    # A login shell, for the user's PATH: without it agent-lane can't find jj, and would make a git lane in a jj repo.
    r = subprocess.run([*outside(), os.environ.get("SHELL", "bash"), "-lic", 'exec "$0" "$@"', str(config.BIN / "agent-lane"),
                        "new", lane, "claude", prompt], cwd=st["dir"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise RuntimeError((r.stderr.strip() or "agent-lane didn't start a lane.").splitlines()[-1])
    pane, folder = r.stdout.splitlines()[-1].split(" ", 1)
    return pane[1:], Path(folder)


def every_pane():
    """claude_panes() here and on the other machines, all asked at once."""
    with ThreadPoolExecutor(max(1, len(machines.known))) as pool:
        there = [pool.submit(m.panes) for m in machines.known.values()]
        return claude_panes() + [p for t in there for p in t.result()]


def threads():
    """The page's one list: every session and card, as board.tree nests them."""
    panes = every_pane()
    out = board.tree(panes, project_status(), board.cards())
    out["available"] = available()
    out["usage"] = usage()
    out["offline"] = [m.name for m in machines.known.values() if not m.connected]
    out["missing"] = recovery(panes) + [p for m in machines.known.values() if m.connected for p in m.missing]
    for g in out["groups"]:
        for t in g["threads"]:
            for x in (t, *t["kids"]):
                x["claude"] = (x["claude"] or "")[:300]  # a finished card shows its first line; the chat view has the rest
    return out


def board_start(card_id):
    c = next((c for c in board.cards() if c["id"] == card_id and c["column"] == "Queued"), None)
    if not c:
        raise RuntimeError("That card isn't queued.")
    if c["by"]:
        raise RuntimeError(f"{c['by']} starts this one.")
    if not c["project"]:
        raise RuntimeError("Give the card a project first: **<project>** — <task>.")
    st = project(c["project"])
    name = "-".join(re.findall(r"[a-z0-9]+", c["task"].lower())[:4])[:40] or c["id"]
    if any((Path(st["dir"]) / d).exists() for d in (".git", ".jj")):
        if (board.LANES / Path(st["dir"]).name / name).exists():  # agent-lane would put this agent into that lane's files
            name += "-" + c["id"]
        n, folder = start_lane(st, name, f"{c['task']}\n\nThis folder is your own copy of {st['dir']}, from its last commit. "
                               + (f"The project's notes are in {st['notes']}. " if st.get("notes") else "") + "Commit your work here. Don't push or merge.")
        found_by = {"lane": str(folder.relative_to(board.LANES))}
    else:  # a folder without a repository
        found_by = {"chat": str(uuid.uuid4())}
        n = new_window(st["session"], st["dir"], f"claude --session-id {found_by['chat']} {shlex.quote(c['task'])}", name)
    board.move(card_id, "Running", started=int(time.time()), **found_by)
    return n


def board_open(card_id):
    """The card's session as (socket, pane number). If its window was closed, the conversation opens in a new one."""
    c = next((c for c in board.cards() if c["id"] == card_id), None)
    if not c or not (c["lane"] or c["chat"]):
        raise RuntimeError("brotty doesn't follow this card's session. Look for it in tmux.")
    if p := board.session_of(c, claude_panes()):
        return p["sock"], p["n"]
    if board.starting(c):
        raise RuntimeError("It's still starting. Try again in a moment.")
    sock = "default"
    if c["chat"]:
        st = project(c["project"])
        n = new_window(st["session"], st["dir"], f"claude --resume {c['chat']}")
    elif (board.LANES / c["lane"]).exists():
        ids = [sid for sid, p in remembered().items() if Path(p["path"]).is_relative_to(board.LANES / c["lane"])]
        if len(ids) != 1:
            raise RuntimeError("Choose the lane's exact conversation in Closed sessions or Search.")
        sock, n = resume(ids[0])
    else:
        raise RuntimeError("This card's lane has been removed.")
    board.move(card_id, c["column"], started=int(time.time()))
    return sock, n


def project_of(cwd):
    return board.place({"path": cwd, "where": ""}, project_status())[0]


RECOVERY = Path.home() / ".local/state/brotty/sessions.json"
session_lock = threading.RLock()


def remembered():
    try:
        return json.loads(RECOVERY.read_text())
    except FileNotFoundError:
        return {}


def recovery(panes, dismiss=None):
    """Keep the last location of each identified chat even when tmux itself disappears."""
    with session_lock:
        saved = remembered()
        live = {p["session"]: {k: p[k] for k in ("session", "provider", "title", "where", "path", "sock", "meta", "by", "brotty_goal")}
                for p in panes if p["session"] and not p["lesson"] and "machine" not in p}
        updated = {**saved, **live}
        if dismiss and dismiss not in live:
            updated.pop(dismiss, None)
        if saved != updated:
            RECOVERY.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=RECOVERY.parent, mode="w", delete=False) as f:
                json.dump(updated, f)
            os.replace(f.name, RECOVERY)
        return [p for sid, p in updated.items() if sid not in live]


def available():
    return [a for a in providers.AGENTS if shutil.which(a)]


def usage():
    """Read the local status-line and Codex exporters. A window that already reset says nothing about the new one."""
    rows = []
    for agent in providers.AGENTS:
        report = config.FILE.with_name(f"{agent}_usage.prom")
        try:
            text, at = report.read_text(), report.stat().st_mtime
        except OSError:
            continue
        windows = {}
        for metric, span, value in re.findall(r'^(?:claude_code|codex|pi|opencode)_rate_limit_(used_percent|resets_at_seconds)\{window="(five_hour|seven_day)"\} ([\d.]+)$', text, re.M):
            if re.fullmatch(r"\d+(?:\.\d+)?", value):
                windows.setdefault(span, {})[metric] = float(value)
        for span, w in windows.items():
            if "used_percent" in w and w.get("resets_at_seconds", 0) > time.time():
                rows.append({"agent": agent, "span": "5h" if span == "five_hour" else "7d", "at": at,
                             "remaining": max(0, 100 - w["used_percent"]), "reset": w["resets_at_seconds"]})
    return rows


def open_agent(p, args):
    """Start in a separate window so the original conversation survives a handoff."""
    sock, session, cwd = p["sock"], p["where"].rsplit(":", 1)[0], Path(p["path"])
    if not cwd.is_absolute() or not cwd.is_dir():
        raise RuntimeError(f"The folder is gone: {cwd}")
    executable = shutil.which(args[0])
    if not executable:
        raise RuntimeError(f"{args[0]} is missing from the gateway's PATH.")
    exists = not tmux(sock, "has-session", "-t", f"={session}").returncode
    target = ["new-window", "-t", f"={session}:"] if exists else ["new-session", "-s", session]
    cmd = ["tmux", "-L", sock, "-f", "/dev/null", *target, "-dP", "-F", "#{pane_id}", "-c", str(cwd)]
    if cwd.is_relative_to(board.LANES):
        cmd += ["-n", cwd.name]
    r = subprocess.run([*(outside(sock) if not exists else []), *cmd, "env", executable, *args[1:]], capture_output=True, text=True, timeout=10)
    pane = r.stdout.strip()
    if r.returncode or not re.fullmatch(r"%\d+", pane):
        raise RuntimeError(r.stderr.strip() or "tmux didn't start the new window.")
    for key in ("meta", "by", "brotty_goal"):
        if p.get(key):
            tmux(sock, "set-option", "-pt", pane, "@" + key, p[key])
    return sock, pane[1:]


def mission(st, agent, worker, goal):
    goal = " ".join(goal.split())
    if not goal or len(goal) > 500 or any(ord(c) < 32 for c in goal):
        raise RuntimeError("Give the mission a goal of up to 500 characters.")
    if agent not in available() or worker not in available():
        raise RuntimeError("Choose installed agents for this mission.")
    if not any((Path(st["dir"]) / vcs).exists() for vcs in (".git", ".jj")):
        raise RuntimeError("Missions need a git or jj checkout for the lanes.")
    area = secrets.token_hex(4)
    owner = "meta-" + area
    cards = shlex.join([sys.executable, str(Path(board.__file__).resolve())])
    lane = shlex.quote(str(config.BIN / "agent-lane"))
    prompt = f"""Orchestrate this mission in {st['name']}. Goal: {goal}
Break the goal into independent tasks. Use up to three {worker} workers at a time, each in its own lane.
You are already the orchestrator {owner}. For each task choose a unique name starting with {area}-.
1. Queue a card with {cards} add --by {owner} {shlex.quote(st['name'])} "<name>: <task>" and keep its id.
2. Run {lane} new <name> {worker} "<brief>". Include scope, verification, and instructions to commit locally only.
3. Use the returned absolute lane directory with {cards} move <id> Running "<directory>".
4. Monitor with {lane} wait and {lane} show. Never answer a worker's permissions. Ask me for decisions.
5. Check each result and tests. Record results or blockers with {cards} note <id> "<summary>".
Move checked work with {cards} move <id> Review. Leave approval and merging to me.
Do not push, merge, delete lanes, or start unrelated work. Report progress, failed attempts and next steps."""
    return open_agent({"where": st["session"] + ":0", "path": st["dir"], "sock": "default",
                       "meta": owner, "brotty_goal": goal}, [agent, *(["--prompt"] if agent == "opencode" else []), prompt])


def resume(sid):
    """Resume only the requested conversation, or focus its existing pane."""
    with session_lock:
        if p := next((p for p in claude_panes() if p["session"] == sid), None):
            return p["sock"], p["n"]
        agent = next((a for a in providers.AGENTS if sid.startswith(a + "-")), "claude")
        raw = sid.removeprefix(agent + "-")
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", raw):
            raise RuntimeError("Invalid conversation ID.")
        p = remembered().get(sid)
        if not p:
            cwd = Path(search.folder(sid) or "")
            if not cwd.is_absolute():
                raise RuntimeError("Cannot find that conversation.")
            if cwd.is_relative_to(board.LANES):
                session = cwd.relative_to(board.LANES).parts[0] + " lanes"
            else:
                session = next((p["session"] for p in project_status() if p["name"] == project_of(str(cwd))), cwd.name)
            p = {"path": str(cwd), "sock": "default", "where": re.sub("[.:]", "_", session) + ":0"}
        args = [agent, {"codex": "resume", "claude": "--resume", "pi": "--session", "opencode": "--session"}[agent], raw]
        return open_agent(p, args)


def handoff(sock, n, sid, agent):
    p = next((p for p in claude_panes() if p["sock"] == sock and p["n"] == n), None)
    if not p or not sid or p["session"] != sid:
        raise RuntimeError("That conversation has changed. Reopen it before switching.")
    if p["provider"] == "claude":
        messages = chat_messages(p["cwd"], sid)
    else:
        c = agent_pane(sock, n)
        screen = tmux(sock, "capture-pane", "-p", "-t", f"%{n}").stdout
        if not c or c[0] != p["provider"] or c[2] != p["path"]:
            raise RuntimeError("The agent changed. Reopen it before switching.")
        current, messages = providers.conversation(c[0], c[1], c[2], c[4], screen, read_chat)
        if current != sid:
            raise RuntimeError("That conversation changed before switching.")
    if not any(m["role"] == "you" for m in messages):
        raise RuntimeError("No conversation to hand off yet.")
    if agent not in providers.AGENTS or agent == p["provider"] or not shutil.which(agent):
        raise RuntimeError("That agent isn't available here.")
    folder = RECOVERY.parent / "handoffs"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=folder, mode="w", suffix=".md", delete=False) as f:
        print(f"Source conversation {sid}\nWorking directory {p['path']}\n", file=f)
        if p["question"]:
            print("Unanswered question", p["question"], file=f)
        files = list(dict.fromkeys(m.get("edit", m)["file"] for m in messages if "edit" in m or "file" in m))
        if files:
            print("Files edited", *files, sep="\n", file=f)
        for m in messages:
            if m["role"] != "tool":
                print("\n##", m["role"], "\n", m["text"], file=f)
    prompt = (f"Read the handoff in {f.name} as historical context. Summarize progress, open questions and next steps. "
              "The original session may still be running. Wait for my next instruction before changing anything.")
    return open_agent(p, [agent, *(["--prompt"] if agent == "opencode" else []), prompt])


def on_desk(sock):
    """Panes you've had in front of you at the computer in the last two minutes."""
    out = tmux(sock, "list-clients", "-F", "#{client_control_mode} #{client_activity} #{pane_id}").stdout
    return {pane[1:] for control, at, pane in (l.split() for l in out.splitlines())
            if control == "0" and time.time() - int(at) < 120}


def seen(sock, n):
    tmux(sock, "set-option", "-p", "-u", "-t", f"%{n}", "@brotty_done")


def mark_finished(panes, finished):
    """@brotty_done on the panes in `finished`; off those you've since had in front of you at the computer."""
    for p in finished:
        tmux(p["sock"], "set-option", "-p", "-t", f"%{p['n']}", "@brotty_done", "1")
    for sock in {p["sock"] for p in panes if p["done"]}:
        for n in on_desk(sock) & {p["n"] for p in panes if p["done"] and p["sock"] == sock}:
            seen(sock, n)


def watch_sessions():
    """Alert once when a session starts waiting on a question, or finishes a piece of work. A finished
    one is marked @brotty_done until you've looked at it, here or at the computer; the mark is a tmux
    option so that it outlives a gateway restart."""
    last = {}
    while True:
        try:
            panes = every_pane()
        except Exception:
            panes = []
        here = [p for p in panes if "machine" not in p]  # another machine marks its own as finished
        try:
            recovery(here)
            board.sync(here)
        except Exception as e:  # a hand-edited board must never stop the alerts
            print("board sync:", e, flush=True)
        s, finished = settings(), []
        for p in panes:
            key = f"{p['sock']}/{p['n']}"
            prev, last[key] = last.get(key), p["state"]
            link = f"{PAGE_URL}/#s={key}"
            if prev is None:
                continue  # first sight after a restart: no alert for a state we didn't see change
            if p["state"] == "needs you" and prev != "needs you" and s["notify_needs"]:
                telegram_send(f"🟡 {p['title']} needs you\n{p.get('question') or ''}\n\n{link}")
            elif prev == "working" and p["state"] == "idle":
                finished.append(p)
                if s["notify_done"]:
                    said = (p["claude"] or "").split("\n")[0][:300]
                    telegram_send(f"✅ {p['title']} finished\n{said}\n\n{link}")
        try:
            mark_finished(here, [p for p in finished if p in here])
        except Exception as e:  # a slow tmux must never stop the alerts either
            print("finished marks:", e, flush=True)
        time.sleep(10)


def pane_is_claude(sock, n):
    r = tmux(sock, "display-message", "-p", "-t", f"%{n}", "#{pane_current_command}")
    return r.returncode == 0 and r.stdout.strip() == "claude"


# Phone width: a session open on the phone has its tmux window narrowed to the columns the phone
# shows, so Claude Code redraws at that width; at the desk's ~190 columns the text was unreadably
# small. In a split window the session's pane is zoomed too, or it would get only its share of that
# width. The window's own width, the pane it was on and the last view are kept in tmux options
# (@brotty_width, @brotty_pane, @brotty_seen), so a gateway restart can't leave a window that way.
PHONE_IDLE_S = 20  # no screen fetch for this long = the phone has stopped looking


def pane_folder(sock, n):
    r = tmux(sock, "display-message", "-p", "-t", f"%{n}", "#{pane_current_path}")
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


agent_input_lock = threading.Lock()


def send_agent(sock, n, req, comments=None):
    target = f"%{n}"
    current = agent_pane(sock, n)
    agent = req.get("provider")
    if not current or current[0] != agent:
        raise RuntimeError("That pane is no longer running the same agent.")

    def check():
        ansi = tmux(sock, "capture-pane", "-p", "-e", "-t", target).stdout
        c = agent_pane(sock, n)
        if not c or c[:3] != current[:3]:
            raise RuntimeError("The agent changed. Nothing submitted.")
        screen = CODES.sub("", ansi)
        return providers.menu(agent, screen, ansi), providers.input_box(agent, ansi, c[3], CODES)

    def press(key):
        if tmux(sock, "send-keys", "-t", target, key).returncode:
            raise RuntimeError("The agent didn't receive the key.")

    if req.get("session"):
        screen = tmux(sock, "capture-pane", "-p", "-t", target).stdout
        if providers.conversation(agent, current[1], current[2], current[4], screen, read_chat)[0] != req["session"]:
            raise RuntimeError("That conversation changed. Nothing sent.")
    if "screen" in req and req.get("key") in SESSION_KEYS | {"Left", "Right", "s"}:
        ansi = tmux(sock, "capture-pane", "-p", "-e", "-t", target).stdout
        if not ansi.strip() or ansi.rstrip() != req["screen"] or current != agent_pane(sock, n):
            raise RuntimeError("The screen changed. Check it before pressing a key.")
        if req["key"] == "s":
            screen = CODES.sub("", ansi).rstrip()
            if (agent != "codex" or not screen.endswith(providers.CODEX_REASONING_FOOTERS)
                    or not providers.codex_menu(screen)):
                raise RuntimeError("Codex isn't asking for reasoning effort.")
        return press(req["key"])
    menu, draft = check()
    if "menu" in req:
        for _ in range(12):
            if (not menu or menu["selected"] == "0" or not isinstance(req["menu"], dict)
                    or any(menu[k] != req["menu"].get(k) for k in ("text", "options"))
                    or not any(o["n"] == req.get("text") for o in menu["options"])):
                raise RuntimeError("That question has gone or changed. Nothing submitted.")
            if menu["selected"] == req["text"]:
                return press("Enter")
            forward = int(menu["selected"]) < int(req["text"])
            press(("Right" if forward else "Left") if agent == "opencode" else ("Down" if forward else "Up"))
            time.sleep(0.12)
            menu, draft = check()
        raise RuntimeError("Could not select that answer.")
    if menu or draft is None:
        raise RuntimeError("Check the terminal. The message box isn't ready.")
    if req.get("key") in SESSION_KEYS and req["key"] != "Enter":
        return press(req["key"])
    if draft:
        if req.get("draft") == draft:
            return press("C-u" if req.get("clear") else "Enter")
        raise RuntimeError("There is already text in the terminal. Send or clear it first.")
    text = comments() if comments else req.get("text")
    if not text or "\x1b" in text:
        raise RuntimeError("No message to send.")
    text = text.rstrip("\n")
    buf = "brotty-" + secrets.token_hex(8)
    if tmux(sock, "load-buffer", "-b", buf, "-", stdin=text).returncode:
        raise RuntimeError("tmux didn't take the message.")
    if check() != (None, "") or tmux(sock, "paste-buffer", "-p", "-d", "-b", buf, "-t", target).returncode:
        tmux(sock, "delete-buffer", "-b", buf)
        raise RuntimeError("The agent changed before paste. Nothing submitted.")
    for _ in range(10):
        time.sleep(0.1)
        menu, draft = check()
        if menu or draft is None:
            break
        lines = len(text.splitlines())
        if draft and ("".join(draft.split()) == "".join(text.split())
                      or (agent == "codex" and draft == f"[Pasted Content {len(text)} chars]")
                      or (agent == "opencode" and draft == f"[Pasted ~{lines} lines]")
                      or (agent == "pi" and re.fullmatch(rf"\[paste #\d+ \+{lines} lines\]", draft))):
            return press("Enter")
    raise RuntimeError("Couldn't verify the paste. Check the terminal before sending again.")


def send_review(sock, n, folder, base):
    """Your unsent comments on the diff, pasted into the session as one message."""
    if not pane_is_claude(sock, n):
        raise RuntimeError("That pane is no longer running Claude Code.")
    screen = tmux(sock, "capture-pane", "-p", "-t", f"%{n}").stdout
    if screen_menu(screen) or UNNUMBERED.search(screen):  # the Enter would answer it
        raise RuntimeError("Claude is asking you something. Answer that first, then send your comments.")
    text = review.prompt(folder, base)
    if not text:
        raise RuntimeError("There's nothing new to send.")
    # Pasted as one piece (-p), since a typed newline would press Enter halfway through.
    if (tmux(sock, "load-buffer", "-b", "brotty", "-", stdin=text.rstrip("\n")).returncode
            or tmux(sock, "paste-buffer", "-p", "-d", "-b", "brotty", "-t", f"%{n}").returncode):
        raise RuntimeError("tmux didn't take the comments, and they now count as sent. They're in ~/.local/share/tuicr-popup/reviews.md.")
    time.sleep(0.5)
    tmux(sock, "send-keys", "-t", f"%{n}", "Enter")


def phone_width(sock, n, cols):
    r = tmux(sock, "display-message", "-p", "-t", f"%{n}", "\t".join([
        "#{window_id}", "#{window_width}", "#{@brotty_width}", "#{window_panes}", "#{window_zoomed_flag}", "#{pane_active}", "#{@brotty_pane}"]))
    if r.returncode:
        return
    wid, width, own, panes, zoomed, active, was_on = r.stdout.rstrip("\n").split("\t")
    if panes != "1" and not (zoomed == "1" and active == "1"):
        if not was_on:
            was_on = tmux(sock, "display-message", "-p", "-t", wid, "#{pane_id} #{window_zoomed_flag}").stdout.strip()
            tmux(sock, "set-option", "-w", "-t", wid, "@brotty_pane", was_on)
        if zoomed == "1":  # on another pane; -Z only toggles
            tmux(sock, "resize-pane", "-Z", "-t", wid)
        tmux(sock, "resize-pane", "-Z", "-t", f"%{n}")
    if not own:
        own = width
        tmux(sock, "set-option", "-w", "-t", wid, "@brotty_width", own)
    tmux(sock, "set-option", "-w", "-t", wid, "@brotty_seen", str(int(time.time())))
    cols = min(cols, int(own))  # narrower for a phone, never wider than the desk made it
    if int(width) != cols:
        tmux(sock, "resize-window", "-t", wid, "-x", str(cols))


def restore_widths():
    """Give windows back their own width and pane once the phone stops looking (an attached window
    then follows its client again; a detached one keeps the width it had)."""
    while True:
        for sock in tmux_servers():
            out = tmux(sock, "list-windows", "-a", "-F", "#{window_id}\t#{@brotty_seen}\t#{@brotty_width}\t#{window_zoomed_flag}\t#{@brotty_pane}").stdout
            for line in out.splitlines():
                wid, seen, own, zoomed, was_on = line.split("\t")
                if seen and time.time() - int(seen) > PHONE_IDLE_S:
                    if was_on and zoomed == "1":  # not if you've unzoomed it yourself since
                        pane, was_zoomed = was_on.split()
                        tmux(sock, "resize-pane", "-Z", "-t", wid)
                        tmux(sock, "select-pane", "-t", pane)
                        if was_zoomed == "1":
                            tmux(sock, "resize-pane", "-Z", "-t", pane)
                    tmux(sock, "resize-window", "-t", wid, "-x", own)
                    for opt in ("window-size", "@brotty_seen", "@brotty_width", "@brotty_pane"):
                        tmux(sock, "set-option", "-w", "-u", "-t", wid, opt)
        time.sleep(5)


def whisper_model(name):
    w = whisper[name]
    with w["lock"]:
        if w["model"] is None:
            from faster_whisper import WhisperModel
            w["model"] = WhisperModel(name, device="cpu", compute_type="int8")
    return w


def transcribe(audio: bytes, name="small.en") -> str:
    w = whisper_model(name)
    with w["lock"], tempfile.NamedTemporaryFile(suffix=".audio") as f:
        f.write(audio); f.flush()
        try:
            segments, _ = w["model"].transcribe(f.name, vad_filter=name == "small.en", beam_size=5 if name == "small.en" else 1)
            return " ".join(s.text.strip() for s in segments).strip()
        except Exception:  # a partial recording can end mid-frame; the next one will be whole
            return ""


def xdo(ag, *args):
    subprocess.run(["podman", "exec", ag["container"], "xdotool", *args], capture_output=True, timeout=10)


# --- replay pages -------------------------------------------------------------------

STYLE = """<meta name="viewport" content="width=device-width, initial-scale=1"><style>
body{margin:0;background:#000;color:#fff;font:15px/1.4 -apple-system,system-ui,sans-serif}
main{max-width:46rem;margin:0 auto;padding:1rem} a{color:#64d2ff} .dim{color:rgba(255,255,255,.6)}
.run{display:block;padding:.8rem 0;border-bottom:1px solid #222;text-decoration:none;color:#fff}
.step{padding:.6rem 0;border-bottom:1px solid #222;overflow-wrap:anywhere} .tool{font-family:ui-monospace,monospace;font-size:.85rem}
.say{font-style:italic} .err{color:#ff453a} img{width:100%;border-radius:6px;margin-top:.4rem}
</style>"""


def readable(text):
    """Drop Playwright's code blocks and page dumps; keep what happened."""
    text = re.sub(r"```.*?```", "", text or "", flags=re.S)
    text = re.sub(r"Ran Playwright code|- \[Snapshot\]\([^)]*\)", "", text)
    return re.sub(r"\s*###\s*", " · ", text).strip(" ·")


def short(x, n):
    s = x if isinstance(x, str) else json.dumps(x)
    return s if len(s) <= n else s[:n] + "…"


def run_summary(run_dir):
    t = run_dir / "task.txt"
    task = t.read_text() if t.exists() else None
    result = next((d for d in reversed(read_stream(run_dir)) if d.get("type") == "result"), {})
    return task, result


def runs_page():
    rows = []
    for d in sorted((p for p in RUNS.iterdir() if (p / "stream.jsonl").exists()),
                    key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
        _, result = run_summary(d)
        when = time.strftime("%d %b %H:%M", time.localtime((d / "stream.jsonl").stat().st_mtime))
        first = re.sub(r"[*`]", "", (result.get("result") or result.get("subtype") or "").split("\n")[0])
        rows.append(f'<a class="run" href="/runs/{html.escape(d.name)}"><b>{html.escape(d.name)}</b>'
                    f' <span class="dim">{when} · ${result.get("total_cost_usd", 0):.2f}</span><br>'
                    f'<span class="dim">{html.escape(short(first, 140))}</span></a>')
    return (f"<!doctype html><title>brotty runs</title>{STYLE}<main><p><a href='/'>← agents</a></p>"
            f"<h1>Past runs</h1><p class='dim'>Today: ${spent_today():.2f} of ${DAILY_CAP_USD:.0f}</p>"
            + "".join(rows) + "</main>")


def replay_page(run_dir):
    stream, n, out = read_stream(run_dir), 0, []
    results = {c["tool_use_id"]: c for d in stream if d.get("type") == "user"
               for c in (d["message"]["content"] if isinstance(d["message"]["content"], list) else [])
               if isinstance(c, dict) and c.get("type") == "tool_result"}
    for d in stream:
        if d.get("type") != "assistant":
            continue
        for c in d["message"]["content"]:
            if c.get("type") == "text" and c["text"].strip():
                out.append(f'<div class="step">{html.escape(re.sub(r"[*`]", "", c["text"]))}</div>')
            if c.get("type") != "tool_use":
                continue
            n += 1
            name, args = c["name"].split("__")[-1], c["input"]
            r = results.get(c["id"], {})
            body = r.get("content")
            body = body if isinstance(body, str) else " ".join(
                x.get("text", "") for x in (body or []) if isinstance(x, dict))
            frame = run_dir / "frames" / f"{n:03d}.jpg"
            if name == "say":
                line = f'<div class="say">“{html.escape(args.get("line", ""))}”</div>'
            else:
                line = (f'<div class="tool">{n}. {html.escape(name)} {html.escape(short(args, 160))}</div>'
                        f'<div class="dim{" err" if r.get("is_error") else ""}">{html.escape(short(readable(body), 220))}</div>')
            img = (f'<img loading="lazy" src="/runs/{html.escape(run_dir.name)}/frames/{n:03d}.jpg">'
                   if frame.exists() and name != "say" else "")
            out.append(f'<div class="step">{line}{img}</div>')
    task, result = run_summary(run_dir)
    return (f"<!doctype html><title>{html.escape(run_dir.name)}</title>{STYLE}<main>"
            f"<p><a href='/runs'>← runs</a></p><h1>{html.escape(run_dir.name)}</h1>"
            f"<p><b>Task:</b> {html.escape(task or '?')}</p>" + "".join(out) +
            f"<div class='step'><b>Result</b> <span class='dim'>${result.get('total_cost_usd', 0):.2f}"
            f" · {html.escape(str(result.get('subtype', '')))}</span><br>"
            f"{html.escape(re.sub(r'[*`]', '', result.get('result') or ''))}</div></main>")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, body=b"", ctype="application/json", cache="no-store"):
        self.send_response(code)
        if len(body) > 1000 and not ctype.startswith(("image/", "font/", "video/")) and "gzip" in self.headers.get("Accept-Encoding", ""):
            body = gzip.compress(body, 5)  # a phone's line is the slow part
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    def via_serve(self):
        return self.headers.get("X-Forwarded-For") is not None

    def by_password(self):
        # Without Tailscale nothing else says who's asking, so then nobody gets in until there is one.
        return bool(login.stored()) or not TAILSCALE

    def shut_out(self):
        """Sends the login page, and says so, to anyone who has to log in first."""
        if not self.by_password() or self.trusted():
            return False
        self.send(401, login.page(), "text/html; charset=utf-8")
        return True

    def trusted(self):
        """Someone logged in; or, with no password set, the user's own devices via tailscale serve and processes on
        this box's loopback (which neither the desktop container nor brotty's sandbox can reach)."""
        if self.by_password():
            return login.valid(self.headers.get("Cookie"))
        if not self.via_serve():
            return True
        # tailscale serve overwrites these headers, so a client can't forge them.
        return (self.headers["X-Forwarded-For"] != SELF_IP
                and bool(self.headers.get("Tailscale-User-Login")))

    def elsewhere(self):
        """(machine, path there) of a request for another machine's session, or for something it should save or list."""
        if m := re.fullmatch(r"/sessions/([\w-]+)@([\w.-]+)(/.*)", self.path):
            return machines.known.get(m[2]), f"/sessions/{m[1]}{m[3]}"
        if m := re.fullmatch(r"/on/([\w.-]+)(/(?:upload|commands\?.*|search/[\w-]+/(?:resume|dismiss)))", self.path):
            return machines.known.get(m[1]), m[2]

    def pass_on(self, machine, path):
        if not machine:
            return self.send(404)
        try:
            code, ctype, body = machine.ask(self.command, path, self.body() if self.command == "POST" else None)
        except (OSError, http.client.HTTPException):
            return self.send(502, json.dumps({"error": f"{machine.name} isn't answering."}).encode())
        self.send(code, body, ctype)

    def do_GET(self):
        if self.path == "/favicon.png" and (icon := DIST / "favicon.png").is_file():
            return self.send(200, icon.read_bytes(), "image/png")
        if self.shut_out():
            return
        if self.path == "/":
            page = DIST / "index.html"
            if not page.exists():
                return self.send(503, b"The page isn't built. In brotty's folder on the server: cd web && npm ci && npm run build", "text/plain")
            self.send(200, page.read_bytes(), "text/html; charset=utf-8")
        elif (m := re.fullmatch(r"/assets/([\w-]+\.(js|css|woff2))", self.path)) and (DIST / "assets" / m[1]).exists():
            self.send(200, (DIST / "assets" / m[1]).read_bytes(), {"js": "text/javascript", "css": "text/css", "woff2": "font/woff2"}[m[2]],
                      "max-age=31536000, immutable")  # the name changes with the contents
        elif self.path == "/health":
            up = lambda c: subprocess.run(["podman", "exec", c, "true"], capture_output=True,
                                          timeout=10).returncode == 0
            self.send(200, json.dumps({**({"desktop": up(container_of(MAIN)), "egress": up("brotty-egress")} if DESKTOPS else {}),
                                       "agent": shutil.which("claude") is not None,
                                       "spent": spent_today(), "cap": DAILY_CAP_USD}).encode())
        elif self.path == "/agents":
            with agents_lock:
                listed = [{k: ag[k] for k in ("id", "name", "state", "task", "last", "fresh", "light", "ended")}
                          for ag in agents.values()]
            self.send(200, json.dumps({"agents": listed, "max": MAX_AGENTS, "running": running_agents(),
                                       "keep_s": FRESH_KEEP_S, "spent": spent_today(),
                                       "cap": DAILY_CAP_USD, "can": {"desktops": DESKTOPS, "voice": VOICE, "lessons": config.LESSONS is not None}}).encode())
        elif (m := re.fullmatch(r"/agents/(\w+)/(screen\.jpg|console|history)(\?.*)?", self.path)) and m[1] in agents:
            ag = agents[m[1]]
            if m[2] == "console":
                self.send(200, console_tail(ag).encode(), "text/plain; charset=utf-8")
            elif m[2] == "history":  # the conversation since the gateway started, for the chat view
                with cond:
                    convo = [e for e in events if e.get("agent") == ag["id"] and e["kind"] in ("you", "say", "result")]
                self.send(200, json.dumps(convo[-200:]).encode())
            else:
                self.send(200, grab_screen(ag), "image/jpeg")
        elif self.path.startswith(("/runs", "/threads", "/sessions", "/settings", "/learn", "/projects", "/search", "/on/")) and not self.trusted():
            self.send(403, b"Only from your own devices.", "text/plain")
        elif there := self.elsewhere():
            self.pass_on(*there)
        elif self.path == "/learn":
            p = learn_pane()
            msgs = transcript_messages(p["cwd"], p["session"], 2_000_000)[-80:] if p else []
            self.send(200, json.dumps({"pane": p, "messages": msgs}).encode())
        elif self.path == "/settings":
            self.send(200, json.dumps({**settings(), "own_bot": alert_bot() is not None}).encode())
        elif self.path == "/threads":
            self.send(200, json.dumps(threads()).encode())
        elif self.path == "/threads/briefing":
            now = datetime.now()
            start = now.replace(hour=18, minute=0, second=0, microsecond=0)
            if now < start:
                start -= timedelta(days=1)
            self.send(200, json.dumps({"since": start.timestamp(), "updates": search.briefing(start.timestamp(), project_of)}).encode())
        elif self.path.startswith("/commands"):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            cwd, agent = query.get("cwd", [""])[0], query.get("agent", ["claude"])[0]
            commands = {"codex": "status model permissions review resume compact plan new", "pi": "session model resume settings compact new tree", "opencode": "models sessions new compact agents help"}
            self.send(200, json.dumps([{"name": name} for name in commands[agent].split()] if agent in commands else slash_commands(cwd)).encode())
        elif self.path == "/projects":
            self.send(200, json.dumps(project_status()).encode())
        elif m := re.fullmatch(r"/sessions/([\w-]+)/(\d+)/chat(\?.*)?", self.path):
            ansi = tmux(m[1], "capture-pane", "-p", "-e", "-t", f"%{m[2]}").stdout
            screen = CODES.sub("", ansi)
            if c := agent_pane(m[1], m[2]):
                agent, pid, cwd, cursor, title = c
                sid, msgs = providers.conversation(agent, pid, cwd, title, screen, read_chat)
                menu = providers.menu(agent, screen, ansi)
                busy = "Working…" if working(agent, title, screen) else None
                draft = providers.input_box(agent, ansi, cursor, CODES)
                fields = {"mode": None, "draft": {"text": draft} if draft else None}
                queued = []
            else:
                if not (session := pane_session(m[1], m[2])):
                    return self.send(404)
                msgs = chat_messages(*session)
                # The spinner line ("✻ Crunching… (12s)"); its "esc to interrupt" hint sometimes sits on the mode line instead.
                busy = next((l.strip() for l in unframe(screen) if re.match(r"\s*[✻✶✳✢✽·*]\s+\S+…", l)), None) \
                    or ("Working…" if "esc to interrupt" in screen else None)
                menu = full_menu(screen, lambda: session)
                # Nothing waits for a Claude that's free: what's left then is from one that was stopped.
                queued = [t for q in chat_cache.get(transcript_path(*session), (0, [], [], None))[2] if (t := said(q))] if busy or menu else []
                fields = screen_input(ansi)
            msgs = [*map(without_patch, msgs[-600:])]
            tag = hashlib.md5(json.dumps(msgs).encode()).hexdigest()[:12]  # the page says which messages it has, and they aren't sent again
            self.send(200, json.dumps({"tag": tag, **({} if f"have={tag}" in (m[3] or "") else {"messages": msgs}), "menu": menu, "busy": busy, "queued": queued, **fields}).encode())
        elif m := re.fullmatch(r"/sessions/([\w-]+)/(\d+)/edits/(\w+)", self.path):
            e = edit_shown(*m.groups())
            self.send(200, json.dumps(e).encode()) if e else self.send(404)
        elif m := re.fullmatch(r"/sessions/([\w-]+)/(\d+)/screen(\?.*)?", self.path):
            if (cols := re.search(r"[?&]cols=(\d+)", m[3] or "")) and (pane_is_claude(m[1], m[2]) or agent_pane(m[1], m[2])):
                phone_width(m[1], m[2], max(40, min(250, int(cols[1]))))
            r = tmux(m[1], "capture-pane", "-p", "-e", "-t", f"%{m[2]}")
            self.send(200 if r.returncode == 0 else 404, r.stdout.encode(), "text/plain; charset=utf-8")
        elif m := re.fullmatch(r"/sessions/([\w-]+)/(\d+)/clip\?(.*)", self.path):
            q = dict(urllib.parse.parse_qsl(m[3]))
            try:
                kind, data = review.clip(pane_folder(m[1], m[2]), q["base"], q["file"])
            except (RuntimeError, OSError, KeyError, TypeError) as e:
                return self.send(400, str(e).encode(), "text/plain")
            self.send(200, data, kind)
        elif m := re.fullmatch(r"/sessions/([\w-]+)/(\d+)/diff(\?.*)?", self.path):
            q = dict(urllib.parse.parse_qsl((m[3] or "")[1:]))
            if not (folder := pane_folder(m[1], m[2])):
                return self.send(404)
            try:
                d = review.read(folder, q.get("base", ""), q.get("to", ""))
                body = json.dumps({**d, "reviewer": providers.reviewer() if shutil.which("codex") else None})
            except Exception as e:  # not a repository, no commits yet: said in the pane
                body = json.dumps({"error": str(e) or type(e).__name__})
            tag = hashlib.sha1(body.encode()).hexdigest()  # an open diff is asked for every few seconds and can be big
            self.send(204) if q.get("have") == tag else self.send(200, (body[:-1] + f', "tag": "{tag}"}}').encode())
        elif self.path.startswith("/search?"):
            q = dict(urllib.parse.parse_qsl(self.path.partition("?")[2]))
            search.read(CLAUDE_HOME / "projects", parse_transcript)
            self.send(200, json.dumps((search.like if "like" in q else search.find)(q.get("q", ""), project_of)).encode())
        elif m := re.fullmatch(r"/search/([\w-]+)", self.path):
            t = search.talk(m[1], project_of)
            self.send(200, json.dumps(t).encode()) if t else self.send(404)
        elif self.path == "/runs":
            self.send(200, runs_page().encode(), "text/html; charset=utf-8")
        elif m := re.fullmatch(r"/runs/([\w.-]+)", self.path):
            d = RUNS / m[1]
            if (d / "stream.jsonl").exists():
                self.send(200, replay_page(d).encode(), "text/html; charset=utf-8")
            else:
                self.send(404)
        elif m := re.fullmatch(r"/runs/([\w.-]+)/frames/(\d{3})\.jpg", self.path):
            f = RUNS / m[1] / "frames" / f"{m[2]}.jpg"
            self.send(200, f.read_bytes(), "image/jpeg") if f.exists() else self.send(404)
        elif self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with cond:
                i = len(events)  # only new events, plus any approval still waiting for an answer
                pending = [approval_event(a) for a in approvals.values()]
            with viewers["lock"]:
                viewers["n"] += 1
            try:
                if pending:
                    self.wfile.write("".join(f"data: {json.dumps(e)}\n\n" for e in pending).encode())
                    self.wfile.flush()
                while True:
                    with cond:
                        cond.wait_for(lambda: len(events) > i, timeout=15)
                        batch, i = events[i:], len(events)
                    msg = "".join(f"data: {json.dumps(e)}\n\n" for e in batch) or ": ping\n\n"
                    self.wfile.write(msg.encode()); self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with viewers["lock"]:
                    viewers["n"] -= 1
        else:
            self.send(404)

    def do_POST(self):
        if self.path == "/login":
            typed = self.rfile.read(min(4096, int(self.headers.get("Content-Length", 0)))).decode(errors="replace")
            if not login.right(urllib.parse.parse_qs(typed).get("password", [""])[0]):
                return self.send(401, login.page(wrong=True), "text/html; charset=utf-8")
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", f"{login.cookie()}; Path=/; Max-Age={login.DAYS * 86400}; HttpOnly; SameSite=Lax"
                             + ("; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""))
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if self.shut_out():
            return
        # Another site can't add a custom header without a CORS preflight, which this server
        # never approves, so only brotty's own page can start or stop anything.
        if self.headers.get("X-Brotty") != "1":
            return self.send(403, b'{"error": "missing X-Brotty header"}')
        if self.path == "/approval/request":
            # Only brotty's tool server, on this box's loopback, may ask.
            if self.via_serve():
                return self.send(403, b'{"error": "local only"}')
            req = json.loads(self.body() or b"{}")
            decision = wait_for_approval(req.get("agent", MAIN), req.get("action", "?"), req.get("summary", ""))
            return self.send(200, json.dumps({"decision": decision}).encode())
        if not self.trusted():
            return self.send(403, b'{"error": "only from your own devices"}')
        if there := self.elsewhere():
            return self.pass_on(*there)
        if self.path == "/agents":
            if not DESKTOPS:
                return self.send(404)
            if running_agents() >= MAX_AGENTS:
                return self.send(409, json.dumps({"error": f"At most {MAX_AGENTS} agents running at once: "
                                                            "end a conversation first."}).encode())
            req = json.loads(self.body() or b"{}")
            name = re.sub(r"[^\w .-]", "", req.get("name", ""))[:30].strip()
            fresh, light = bool(req.get("fresh")), bool(req.get("light"))
            try:
                aid = create_agent(name or ("conversation" if fresh else "agent"), fresh, light)
            except RuntimeError as e:
                return self.send(500, json.dumps({"error": str(e)}).encode())
            return self.send(200, json.dumps({"id": aid}).encode())
        if self.path == "/learn/start":
            topic = json.loads(self.body() or b"{}").get("topic", "").strip()
            if not topic:
                return self.send(400, b'{"error": "a topic, please"}')
            try:
                start_lesson(topic)
            except Exception as e:  # say why on the phone, and keep a trace here
                print("learn start failed:", e, flush=True)
                return self.send(500, json.dumps({"error": str(e) or type(e).__name__}).encode())
            print("learn start:", topic[:80], flush=True)
            return self.send(200, b"{}")
        if self.path.startswith("/board/"):
            req = json.loads(self.body() or b"{}")
            try:
                if self.path == "/board/add" and req.get("task", "").strip():
                    return self.send(200, json.dumps(board.add(req.get("project"), req["task"])).encode())
                if self.path == "/board/start":
                    return self.send(200, json.dumps({"sock": "default", "n": board_start(req.get("id"))}).encode())
                if self.path == "/board/open":
                    sock, n = board_open(req.get("id"))
                    return self.send(200, json.dumps({"sock": sock, "n": n}).encode())
                if self.path == "/board/move" and req.get("column") == "Done":
                    board.move(req.get("id"), req["column"])
                    return self.send(200, b"{}")
                if self.path == "/board/remove":
                    board.remove(req.get("id"))
                    return self.send(200, b"{}")
            except Exception as e:
                return self.send(500, json.dumps({"error": str(e) or type(e).__name__}).encode())
            return self.send(400, b'{"error": "bad board request"}')
        if self.path == "/projects/mission":
            try:
                req = json.loads(self.body())
                sock, n = mission(project(req["name"]), req["agent"], req["worker"], req["goal"])
            except Exception as e:
                return self.send(400, json.dumps({"error": str(e)}).encode())
            return self.send(200, json.dumps({"sock": sock, "n": n}).encode())
        if self.path.startswith("/projects/") and (agent := self.path[10:]) in providers.AGENTS:
            try:
                st = project(json.loads(self.body() or b"{}").get("name", ""))
                _, n = open_agent({"where": st["session"] + ":0", "path": st["dir"], "sock": "default"}, [agent])
            except Exception as e:
                return self.send(500, json.dumps({"error": str(e) or type(e).__name__}).encode())
            return self.send(200, json.dumps({"sock": "default", "n": n}).encode())
        if m := re.fullmatch(r"/sessions/([\w-]+)/(\d+)/switch", self.path):
            try:
                req = json.loads(self.body())
                sock, n = handoff(m[1], m[2], req["session"], req["target"])
            except Exception as e:
                return self.send(409, json.dumps({"error": str(e)}).encode())
            return self.send(200, json.dumps({"sock": sock, "n": n}).encode())
        if m := re.fullmatch(r"/search/([\w-]+)/dismiss", self.path):
            recovery(claude_panes(), dismiss=m[1])
            return self.send(200, b"{}")
        if m := re.fullmatch(r"/search/([\w-]+)/resume", self.path):
            try:
                sock, n = resume(m[1])
            except Exception as e:
                return self.send(500, json.dumps({"error": str(e) or type(e).__name__}).encode())
            return self.send(200, json.dumps({"sock": sock, "n": n}).encode())
        if self.path == "/settings":
            s = settings()
            s.update({k: bool(v) for k, v in json.loads(self.body() or b"{}").items() if k in s})
            SETTINGS.write_text(json.dumps(s))
            return self.send(200, json.dumps(s).encode())
        if self.path.startswith("/transcribe"):  # text only; for your sessions it's checked before sending
            if int(self.headers.get("Content-Length", 0)) > 200_000_000:
                return self.send(413, b'{"error": "over 200 MB"}')
            name = "base.en" if "partial" in self.path else "small.en"
            text = transcribe(self.body(), name)
            if "save" not in self.path:
                return self.send(200, json.dumps({"text": text}).encode())
            # A video's speech, kept as a file next to its frames so a session can read it.
            UPLOADS.mkdir(parents=True, exist_ok=True)
            p = UPLOADS / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}-transcript.txt"
            p.write_text(text or "(no speech found)")
            return self.send(200, json.dumps({"text": text, "path": str(p)}).encode())
        if self.path == "/upload":  # an image for one of your sessions; returns where it was saved
            data = self.body()
            ext = next((e for magic, e in IMAGE_MAGIC.items() if data.startswith(magic)), None)
            if not ext or len(data) > 15_000_000:
                return self.send(400, b'{"error": "send a JPEG, PNG, GIF or WebP under 15 MB"}')
            UPLOADS.mkdir(parents=True, exist_ok=True)
            p = UPLOADS / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}.{ext}"
            p.write_bytes(data)
            return self.send(200, json.dumps({"path": str(p)}).encode())
        if m := re.fullmatch(r"/sessions/([\w-]+)/(\d+)/diff/(comment|reply|edit|delete|resolve|reviewed|send|approve|assess)", self.path):
            try:
                if not (folder := pane_folder(m[1], m[2])):
                    raise RuntimeError("This window has been closed.")
                req = json.loads(self.body() or b"{}")
                if m[3] == "assess":
                    if not req.get("model") or req["model"] != providers.reviewer() or not shutil.which("codex"):
                        raise RuntimeError("High-effort Codex review is unavailable on this machine.")
                    review.assess(folder, **req)
                elif m[3] != "send":
                    getattr(review, m[3])(folder, **req)
                elif req.get("provider") in providers.AGENTS[1:]:
                    with agent_input_lock:
                        send_agent(m[1], m[2], req, lambda: review.prompt(folder, req["base"]))
                else:
                    send_review(m[1], m[2], folder, req["base"])
            except Exception as e:
                return self.send(500, json.dumps({"error": str(e) or type(e).__name__}).encode())
            return self.send(200, b"{}")
        if m := re.fullmatch(r"/sessions/([\w-]+)/(\d+)/seen", self.path):
            seen(m[1], m[2])
            return self.send(200, b"{}")
        if m := re.fullmatch(r"/sessions/([\w-]+)/(\d+)/send", self.path):
            req = json.loads(self.body() or b"{}")
            if req.get("provider") in providers.AGENTS[1:]:
                try:
                    with agent_input_lock:
                        send_agent(m[1], m[2], req)
                    return self.send(200, b"{}")
                except RuntimeError as e:
                    return self.send(409, json.dumps({"error": str(e)}).encode())
            if not pane_is_claude(m[1], m[2]):  # never type into a pane that's become a plain shell
                return self.send(409, b'{"error": "that pane is no longer running Claude Code"}')
            target = f"%{m[2]}"
            if "menu" in req:  # an answer to the question the page showed: the next one could be a different permission
                asked = full_menu(tmux(m[1], "capture-pane", "-p", "-t", target).stdout, lambda: pane_session(m[1], m[2]))
                if not same_question(asked, req["menu"]):
                    return self.send(409, b'{"error": "That question has gone or changed. Nothing was sent."}')
                if asked.get("arrows"):
                    label = next((o["label"] for o in asked["options"] if o["n"] == req.get("text")), None)
                    if not label or not move_to(m[1], target, label):
                        return self.send(409, b'{"error": "The answer could not be picked. Nothing was sent."}')
                    req = {"key": "Enter"}
            left = lambda: screen_input(tmux(m[1], "capture-pane", "-p", "-e", "-t", target).stdout)["draft"]
            if req.get("text"):
                if req.get("enter", True) and left():  # it would be sent as the start of your message; Claude puts it back after that
                    tmux(m[1], "send-keys", "-t", target, "C-s")
                    end = time.time() + 5
                    while left():
                        if time.time() > end:
                            return self.send(409, b'{"error": "What was in Claude\'s box could not be put aside. Nothing was sent."}')
                        time.sleep(0.05)
                tmux(m[1], "send-keys", "-t", target, "-l", req["text"])
                if req.get("enter", True):
                    time.sleep(0.15)  # let the TUI take the text before the Enter
                    tmux(m[1], "send-keys", "-t", target, "Enter")
            elif req.get("key") in SESSION_KEYS:
                tmux(m[1], "send-keys", "-t", target, req["key"])
            elif req.get("clear"):  # ctrl+u takes a line at a time, and does nothing once the box is empty
                for _ in range(50):
                    if not left():
                        break
                    tmux(m[1], "send-keys", "-t", target, "C-u")
                    time.sleep(0.1)
            elif req.get("toggle") or req.get("other"):
                # A checklist option: move the cursor (❯) onto its line, then Space. "Type something else"
                # is a text field once picked: a digit opens it in a plain question (Enter then submits);
                # in a checklist, typing on its line ticks it and Enter confirms, leaving Submit to you.
                n = int(req.get("toggle") or req["other"])
                if req.get("other") and not req.get("multi"):
                    for keys in ([str(n)], [req.get("text", "")], ["Enter"]):
                        tmux(m[1], "send-keys", "-t", target, *(["-l"] if keys != ["Enter"] else []), *keys)
                        time.sleep(0.3)
                    return self.send(200, b"{}")
                for _ in range(15):
                    lines = unframe(tmux(m[1], "capture-pane", "-p", "-t", target).stdout)
                    at = next((i for i, l in enumerate(lines) if re.match(rf"\s*(❯\s*)?{n}\.\s", l)), None)
                    cur = next((i for i, l in enumerate(lines) if re.match(r"\s*❯\s*(\d+\.|Submit|Next)", l)), None)
                    if at is None or cur is None:
                        break
                    if at == cur:
                        if req.get("other"):
                            tmux(m[1], "send-keys", "-t", target, "-l", req.get("text", ""))
                            time.sleep(0.3)
                            tmux(m[1], "send-keys", "-t", target, "Enter")
                        else:
                            tmux(m[1], "send-keys", "-t", target, "Space")
                        break
                    if not arrow(m[1], target, "Up" if cur > at else "Down"):
                        return self.send(409, b'{"error": "The answer could not be picked. Nothing was sent."}')
            elif req.get("submit"):  # a checklist: ↓ to its Submit line, then Enter
                for _ in range(15):
                    if re.search(r"^\s*❯\s*(Submit|Next)\s*$", "\n".join(unframe(tmux(m[1], "capture-pane", "-p", "-t", target).stdout)), re.M):
                        tmux(m[1], "send-keys", "-t", target, "Enter")
                        break
                    if not arrow(m[1], target, "Down"):
                        return self.send(409, b'{"error": "The answer could not be picked. Nothing was sent."}')
            elif req.get("mode"):  # Shift-Tab round the modes until the screen shows the one asked for
                now = lambda: screen_input(tmux(m[1], "capture-pane", "-p", "-t", target).stdout)["mode"]
                first = mode = now()
                for _ in range(8):
                    if mode == req["mode"]:
                        break
                    tmux(m[1], "send-keys", "-t", target, "BTab")
                    time.sleep(0.4)
                    if (mode := now()) == first:  # all the way round: this session doesn't offer it
                        return self.send(409, json.dumps({"error": f"this session has no {req['mode']} mode"}).encode())
            return self.send(200, b"{}")
        if m := re.fullmatch(r"/approval/(\w+)", self.path):
            a = approvals.get(m[1])
            choice = json.loads(self.body() or b"{}").get("decision")
            if a and choice in ("approve", "deny"):
                decide(a, choice)
            self.send(200, b"{}")
            return
        m = re.fullmatch(r"/agents/(\w+)/(\w+)", self.path)
        ag = agents.get(m[1]) if m else None
        if not ag:
            return self.send(404)
        action = m[2]
        if action == "task":
            text = json.loads(self.body() or b"{}").get("text", "").strip()
            if text:
                start_run(ag, text)
            self.send(200, json.dumps({"text": text}).encode())
        elif action == "voice":
            text = transcribe(self.body())
            if text:
                start_run(ag, text)
            self.send(200, json.dumps({"text": text}).encode())
        elif action == "stop":
            stop_run(ag); self.send(200, b"{}")
        elif action == "end" and ag["fresh"]:
            if not ag["ended"]:
                end_fresh(ag)
            self.send(200, b"{}")
        elif action == "end":
            stop_run(ag); ag["session"] = None
            set_state(ag, "idle"); self.send(200, b"{}")
        elif action == "remove" and ag["id"] != MAIN:
            remove_agent(ag); self.send(200, b"{}")
        elif action == "takeover":
            # The user drives the agent's screen; the agent stops so the two don't fight.
            stop_run(ag)
            set_state(ag, "takeover")
            self.send(200, b"{}")
        elif action == "input":
            # Never logged or echoed: the user may be typing a password.
            i = json.loads(self.body() or b"{}")
            if i.get("kind") == "click":
                xdo(ag, "mousemove", str(int(i["x"])), str(int(i["y"])), "click", "1")
            elif i.get("kind") == "type":
                xdo(ag, "type", "--delay", "20", "--", str(i.get("text", "")))
            elif i.get("kind") == "key" and i.get("key") in ("Return", "Tab", "BackSpace", "Escape"):
                xdo(ag, "key", i["key"])
            self.send(200, b"{}")
        else:
            self.send(404)


class ProxiedHandler(Handler):
    """Requests from a reverse proxy that logs people in itself, such as Traefik with Authelia, on a second port. The file `sso`
    names has the address to listen on (HOST_LAN_IP) and a secret (BROTTY_PROXY_SECRET). Other machines can reach that address, so
    everything without the secret in X-Brotty-Proxy is refused, including the page. With it, Remote-User says someone logged in:
    the proxy must set both headers itself, over whatever it was sent."""
    def secret_ok(self):
        want = env_value(config.SSO, "BROTTY_PROXY_SECRET") or ""
        return bool(want) and hmac.compare_digest(self.headers.get("X-Brotty-Proxy", ""), want)

    def via_serve(self):
        return True  # never loopback: /approval/request stays local-only

    def trusted(self):
        return self.secret_ok() and bool(self.headers.get("Remote-User"))

    def do_GET(self):
        if not self.secret_ok():
            return self.send(403, b"Open brotty at its proxy's address.", "text/plain")
        super().do_GET()

    def do_POST(self):
        if not self.secret_ok():
            return self.send(403, b"Open brotty at its proxy's address.", "text/plain")
        super().do_POST()


class There(Handler):
    """On another machine, for the gateway that started it (machines.py). Only you can open its socket, so whoever asks is let in."""
    asked = time.time()

    def shut_out(self):
        return False

    def trusted(self):
        There.asked = time.time()
        return True

    def do_GET(self):
        if self.path == "/panes":
            There.asked = time.time()
            panes = claude_panes()
            return self.send(200, json.dumps({"home": str(Path.home()), "panes": panes, "missing": recovery(panes), "available": available()}).encode())
        super().do_GET()


def serve_there(folder):
    """This machine's sessions, until nobody has asked for a minute."""
    class Server(ThreadingHTTPServer):
        address_family = socket.AF_UNIX

        def server_bind(self):  # HTTPServer's own looks up a host name
            self.socket.bind(self.server_address)
            self.server_name, self.server_port = "", 0

    signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # so that the folder goes then too
    try:
        server = Server(f"{folder}/s", There)
        for loop in (watch_sessions, restore_widths, server.serve_forever):
            threading.Thread(target=loop, daemon=True).start()
        while time.time() - There.asked < 60:
            time.sleep(5)
    finally:
        shutil.rmtree(folder)


def serve_proxied():
    ip = env_value(config.SSO, "HOST_LAN_IP")
    if not ip or not env_value(config.SSO, "BROTTY_PROXY_SECRET"):
        return print(f"sso: no HOST_LAN_IP or BROTTY_PROXY_SECRET in {config.SSO}", flush=True)
    try:
        ThreadingHTTPServer((ip, PROXY_PORT), ProxiedHandler).serve_forever()
    except OSError as e:  # e.g. the address changed; the page on localhost still works
        print(f"sso: listening on {ip}:{PROXY_PORT} failed: {e}", flush=True)


if __name__ == "__main__":
    try:
        http_server = ThreadingHTTPServer(("127.0.0.1", config.PORT), Handler)
    except OSError as e:
        sys.exit(f"Cannot listen on 127.0.0.1:{config.PORT}: {e}. Set port in {config.FILE} to use a different port.")
    if config.SSO:
        threading.Thread(target=serve_proxied, daemon=True).start()
    if DESKTOPS:
        discover_agents()
        threading.Thread(target=reap_fresh, daemon=True).start()
    machines.start()
    threading.Thread(target=watch_sessions, daemon=True).start()
    threading.Thread(target=restore_widths, daemon=True).start()
    threading.Thread(target=search.keep_up, args=(CLAUDE_HOME / "projects", parse_transcript), daemon=True).start()
    for name in whisper if VOICE else ():  # load both now, so the first words you say aren't waiting on a download
        threading.Thread(target=whisper_model, args=(name,), daemon=True).start()
    print(f"brotty gateway on 127.0.0.1:{config.PORT}", flush=True)
    if not TAILSCALE and not login.stored():
        print("Nobody can use it yet: set a password with `brotty password`.", flush=True)
    http_server.serve_forever()
