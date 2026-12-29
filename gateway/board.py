"""The agent board: one card per piece of agent work, kept in a Markdown file (`board` in config.toml).

You fill Queued (here, from the phone, or by typing a line in the file). Everything after that
follows the card's Claude Code session: the gateway's session watcher moves it to Running, Needs you
or Review as the session's state changes. Done is yours.

  board.py                      print the board
  board.py add <project> <task> queue a card
  board.py pick                 (tmux) choose a card: jump to its session, or start it if queued
  board.py ask                  (tmux) every question waiting for you, in any session: a number answers it

For an orchestrator, a Claude Code session that runs other agents (its own cards say whose they are):
  board.py add --by <owner> <project> <task> queue a card that only <owner> starts; prints its id
  board.py move <id> <column> [lane folder]  with its lane's folder, brotty follows the session from then on
  board.py note <id> <text>                  what it did, or what you must decide
  board.py remove <id>
"""
import contextlib, fcntl, json, os, re, secrets, subprocess, sys, tempfile, termios, time, tty, urllib.error, urllib.request
from pathlib import Path
from urllib.parse import quote, unquote

import config, login

BOARD = config.BOARD
COLUMNS = ["Queued", "Running", "Needs you", "Review", "Done"]
LIVE = {"Running", "Needs you", "Review"}  # columns that follow their session
DONE_KEEP = 15
START_GRACE_S = 60  # Claude is still starting, so its pane isn't "claude" yet
LANES = Path.home() / "Projects" / ".worktrees"  # where agent-lane keeps each lane's copy of its repo
LOCK = Path.home() / ".local/state/brotty/board.lock"
# `- [ ] **shopdb** — fix the varlen bugs **→** 41 tests pass <!-- id=ab12 lane=ShopDB/fix-varlen started=1797… -->`
# A card's session is the one in its lane, or the conversation `chat` in a project with no repo to make a lane from.
# Not its pane: tmux hands the same numbers out again after a restart. `by` is the orchestrator that owns it.
CARD = re.compile(r"^- \[(?P<box>[ xX])\] (?:\*\*(?P<project>[^*]+)\*\* — )?(?P<task>.*?)(?: \*\*→\*\* (?P<note>.*?))?(?: <!-- (?P<meta>[^>]*) -->)?\s*$")
META = ("id", "by", "lane", "chat", "started")
HEADER = """# Agent board

Agent work as cards. **Queued is yours**: add a line `- [ ] **<project>** — <task>`, or use + in brotty.
▶ Start runs Claude Code on the task; after that brotty moves the card as the session works, asks (Needs you)
and finishes (Review). Tick it into Done when you've looked. Written by brotty; edits here are kept.

"""


@contextlib.contextmanager
def lock():
    """Across processes: orchestrators run board.py while the gateway syncs."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def load():
    """(text before the first column, [card dicts]); lines it doesn't understand stay in their column."""
    text = BOARD.read_text() if BOARD.exists() else HEADER
    head, cards, col = [], [], None
    for line in text.splitlines():
        if (h := re.match(r"## (.+?)\s*$", line)) and h[1] in COLUMNS:
            col = h[1]
        elif col is None:
            head.append(line)
        elif m := CARD.match(line):
            meta = {k: unquote(v) for k, v in (kv.split("=", 1) for kv in (m["meta"] or "").split() if "=" in kv)}
            ticked = m["box"] != " "  # ticked by hand: done, whatever column it was in
            cards.append({"id": meta.get("id") or secrets.token_hex(3), "column": "Done" if ticked else col, "project": m["project"],
                          "task": m["task"], "note": m["note"], "by": meta.get("by"), "lane": meta.get("lane"),
                          "chat": meta.get("chat"), "started": int(meta.get("started", 0)),
                          "new": "id" not in meta or (ticked and col != "Done")})
        elif line.strip():
            cards.append({"column": col, "raw": line})
    return "\n".join(head).rstrip() + "\n", cards


def save(head, cards):
    done = [c for c in cards if c["column"] == "Done" and "raw" not in c]
    drop = {id(c) for c in done[DONE_KEEP:]}  # newest Done first; older ones go
    out = [head]
    for col in COLUMNS:
        out.append(f"## {col}")
        for c in cards:
            if c["column"] != col or id(c) in drop:
                continue
            if "raw" in c:
                out.append(c["raw"])
                continue
            meta = " ".join(f"{k}={quote(str(c[k]))}" for k in META if c.get(k))
            box = "x" if col == "Done" else " "
            project = f"**{c['project']}** — " if c["project"] else ""
            note = f" **→** {c['note']}" if c.get("note") else ""
            out.append(f"- [{box}] {project}{c['task']}{note} <!-- {meta} -->")
        out.append("")
    BOARD.parent.mkdir(parents=True, exist_ok=True)
    BOARD.write_text("\n".join(out).rstrip() + "\n")


def cards():
    with lock():
        head, cs = load()
        if any(c.get("new") for c in cs):
            save(head, cs)  # a card typed by hand gets its id
        return [c for c in cs if "raw" not in c]


def update(fn):
    """Change the board under the lock; fn edits the card list in place and returns a result."""
    with lock():
        head, cs = load()
        out = fn(cs)
        save(head, cs)
        return out


def add(project, task, by=None):
    card = {"id": secrets.token_hex(3), "column": "Queued", "project": project or None,
            "task": " ".join(task.split()), "by": by, "started": 0}
    update(lambda cs: cs.append(card))
    return card


def move(card_id, column, **fields):
    def fn(cs):
        for c in cs:
            if c.get("id") == card_id:
                cs.remove(c)
                c.update(column=column, **fields)
                # top of its new column, so the newest Done is first
                at = next((i for i, x in enumerate(cs) if x["column"] == column), len(cs))
                cs.insert(at, c)
                return c
    return update(fn)


def note(card_id, text):
    def fn(cs):
        for c in cs:
            if c.get("id") == card_id:
                c["note"] = " ".join(text.split())
                return c
    return update(fn)


def remove(card_id):
    def fn(cs):
        cs[:] = [c for c in cs if c.get("id") != card_id]
    update(fn)


def starting(card):
    return time.time() - card["started"] < START_GRACE_S


def session_of(card, panes):
    """The card's session among the gateway's claude_panes(), if it's open."""
    if card.get("lane"):
        mine = [p for p in panes if Path(p["path"]).is_relative_to(LANES / card["lane"])]
        return max(mine, key=lambda p: int(p["n"]), default=None)  # after a takeover, the newest is the lane's agent
    return next((p for p in panes if card.get("chat") and p["chat"] == card["chat"]), None)


def place(pane, projects):
    """(group, lane) of a pane: the project it works in, by folder and then by its tmux session's
    name (for one whose folder isn't its own), else its folder's name."""
    path, lane = Path(pane["path"]), None
    if path.is_relative_to(LANES) and len(path.relative_to(LANES).parts) > 1:
        repo, lane = path.relative_to(LANES).parts[:2]
        return next((p["name"] for p in projects if Path(p["dir"]).name == repo), repo), lane
    inside = [p for p in projects if path.is_relative_to(p["dir"])]
    if inside:
        return max(inside, key=lambda p: len(p["dir"]))["name"], None
    session = pane["where"].rsplit(":", 1)[0]
    return next((p["name"] for p in projects if p["session"] == session),
                "Home folder" if path == Path.home() else path.name), None


def orchestrator_of(thread, metas):
    """The orchestrator a lane belongs to. Its card says; without a card, the area its name starts with
    (the lanes skill's rule for two orchestrators in a project), or the project's only orchestrator."""
    if not thread["lane"]:
        return None
    if thread["card"]:
        return metas.get(thread["card"]["by"])
    area = next((m for name, m in metas.items() if thread["lane"].startswith(name.removeprefix("meta-") + "-")), None)
    return area or (next(iter(metas.values())) if len(metas) == 1 else None)


def tree(panes, projects, cs):
    """Everything running, as project → orchestrator → lanes, and what of it needs you, most urgent first.
    A card sits on its thread; one with no thread open (queued, closed, done) sits where its thread would."""
    groups, threads, loose = {}, {}, []
    group = lambda name: groups.setdefault(name, {"name": name, "threads": [], "cards": []})
    for p in panes:
        name, lane = place(p, projects)
        # agent-lane puts what it is in front of a lane's name, as tmux has no other place for it. Lanes from before 2026-12-26 say "meta: ".
        title = re.sub(r"^(lane|meta[^ :]*): ", "", p["title"]) if lane else p["title"]
        role = p["meta"].replace("meta", "orchestrator", 1) or ("lane" if lane else "")
        t = threads[p["sock"], p["n"]] = {**p, "title": title, "lane": lane, "role": role, "card": None, "kids": [], "cards": []}
        group(name)["threads"].append(t)
    for c in cs:
        p = c["column"] != "Done" and session_of(c, panes)
        if p:
            threads[p["sock"], p["n"]]["card"] = c
        else:
            loose.append({**c, "closed": c["column"] in LIVE and bool(c["lane"] or c["chat"]) and not starting(c)})
            group(c["project"] or "No project")
    metas_of = {name: {t["meta"]: t for t in g["threads"] if t["meta"]} for name, g in groups.items()}
    for name, g in groups.items():
        metas = metas_of[name]
        for t in list(g["threads"]):
            by, _, repo = t["by"].partition(" ")  # agent-lane's word for who started it, maybe from another project or machine
            if (boss := metas_of.get(place({"path": repo, "where": ""}, projects)[0], {}).get(by) or orchestrator_of(t, metas)) and boss is not t:
                g["threads"].remove(t)
                boss["kids"].append(t)
    # A remote lane can finish nesting after its orchestrator's group. Its board entry
    # uses "lane: task" because it has no checkout on this machine.
    for c in loose:
        name = c["project"] or "No project"
        owner = metas_of[name].get(c["by"])
        if owner and c["column"] == "Needs you" and not (c["lane"] or c["chat"]) and ":" in c["task"]:
            lane = c["task"].split(":", 1)[0]
            matches = [t for t in owner["kids"] if t.get("machine") and t["lane"] == lane]
            if len({(t["sock"], t["path"]) for t in matches}) == 1:
                current = max(matches, key=lambda t: int(t["n"]))
                if not current["card"]:
                    current["card"] = c
                    continue
        (owner or groups[name])["cards"].append(c)

    needs = {"question": [], "review": [], "finished": []}
    for g in groups.values():
        for boss in g["threads"]:
            for t in [boss, *boss["kids"]]:
                item = {"group": g["name"], "sock": t["sock"], "n": t["n"], "card": t["card"] and t["card"]["id"]}
                if t["state"] == "needs you":
                    needs["question"].append(item)
                elif t["card"] and t["card"]["column"] == "Review":
                    needs["review"].append(item)
                elif t["done"] and t is boss:  # a lane's orchestrator checks its work first
                    needs["finished"].append(item)
        for c in g["cards"] + [c for t in g["threads"] for c in t["cards"]]:
            if c["column"] in ("Needs you", "Review"):  # a lane brotty can't follow, or closed
                needs["question" if c["column"] == "Needs you" else "review"].append({"group": g["name"], "card": c["id"]})
    return {"groups": [g for g in groups.values() if g["threads"] or g["cards"]], "needs": [{"kind": k, **i} for k, items in needs.items() for i in items]}


def sync(panes):
    """Move each live card to where its session is. `panes` is the gateway's claude_panes()."""
    if not BOARD.exists():
        return
    def fn(cs):
        changed = False
        for c in cs:
            if c["column"] not in LIVE or not (c.get("lane") or c.get("chat")) or starting(c):
                continue
            s = session_of(c, panes)
            if s and s["state"] == "idle" and c.get("by"):
                # Its orchestrator checks the work first, and moves it to Review itself.
                col = "Review" if c["column"] == "Review" else "Running"
            else:  # idle, or the session has ended: what it left is yours to look at
                col = {"working": "Running", "needs you": "Needs you"}.get(s and s["state"], "Review")
            if col != c["column"]:
                c["column"], changed = col, True
        return changed

    with lock():
        head, cs = load()
        if fn(cs):
            save(head, cs)


# --- tmux ---------------------------------------------------------------------------------
def show():
    color = sys.stdout.isatty() or os.environ.get("CLICOLOR_FORCE")
    c = (lambda code, s: f"\033[{code}m{s}\033[0m") if color else (lambda code, s: s)
    tone = {"Queued": "37", "Running": "32", "Needs you": "33", "Review": "36", "Done": "2"}
    every = cards()
    for col in COLUMNS:
        cs = [x for x in every if x["column"] == col]
        print(c("1;" + tone[col], f"{col} ({len(cs)})"))
        for x in cs[:DONE_KEEP]:
            print(f"  {c('2', x['id'])}  {c('1', x['project'] or '—')}  {x['task']}"
                  + (f" → {x['note']}" if x["note"] else "") + (c("2", f"  ({x['by']})") if x["by"] else ""))
        print()


def gateway(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{config.PORT}{path}", None if body is None else json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "X-Brotty": "1", "Cookie": login.cookie()})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=130).read() or b"{}")
    except urllib.error.HTTPError as e:
        return json.loads(e.read())
    except OSError:
        return {"error": "brotty isn't answering. Is its service running?"}


def any_key():
    """A popup closes with its command, so this keeps the last line up until you've read it. Esc works like any other key."""
    before = termios.tcgetattr(sys.stdin)
    tty.setcbreak(sys.stdin)
    try:
        sys.stdin.read(1)
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, before)


def go(sock, n):
    if sock == "default":
        subprocess.run(["tmux", "switch-client", "-t", f"%{n}"])
        subprocess.run(["tmux", "select-pane", "-t", f"%{n}"])
    else:
        print(f"That session is on {sock.split('@')[1]}. Open it there, or on brotty's page." if "@" in sock
              else f"That session is on another tmux server: tmux -L {sock} attach")
        any_key()


def ask():
    """Every question waiting for you, whichever session it's in. A number answers the one you're on."""
    answered = {}  # what was asked, until that session's screen moves on
    while True:
        tree = gateway("/threads")
        if tree.get("error"):
            print(tree["error"])
            return any_key()
        waiting = [(" › ".join(dict.fromkeys([g["name"], *([boss["role"]] if t is not boss else []), *([t["machine"]] if "machine" in t else []), f"{t['role']} {t['title']}".strip()])), t)
                   for g in tree["groups"] for boss in g["threads"] for t in (boss, *boss["kids"])
                   if t["state"] == "needs you" and answered.get((t["sock"], t["n"]), "") != t["menu"]]
        if not waiting:
            print("Nothing is waiting for you.")
            return any_key()
        with tempfile.TemporaryDirectory() as tmp:
            for i, (_, t) in enumerate(waiting):
                menu = t["menu"]
                t["here"] = bool(menu) and menu["whole"] and not menu["submit"] and all(o["checked"] is None for o in menu["options"])
                (Path(tmp) / str(i)).write_text(  # the answers first: a long command would push them out of sight
                    ("\n".join(f"{o['n']}. {o['label']}" for o in menu["options"]) if t["here"] else "Enter goes to its window to answer it.")
                    + "\n\n" + (menu["text"] if menu else t["question"] or "A question without numbers."))
            termios.tcflush(sys.stdin, termios.TCIFLUSH)  # a second press of the number mustn't answer a question you haven't seen
            r = subprocess.run(["fzf", "--disabled", "--prompt=", "--delimiter=\t", "--with-nth=2", "--expect=" + ",".join("123456789"),
                                "--header=a number answers · enter: go to its window · ctrl-d, ctrl-u: scroll · esc: close",
                                "--bind=ctrl-d:preview-half-page-down,ctrl-u:preview-half-page-up",
                                "--preview", f"cat {tmp}/{{1}}", "--preview-window=down,75%,wrap"],
                               input="\n".join(f"{i}\t{name}" for i, (name, _) in enumerate(waiting)), stdout=subprocess.PIPE, text=True)
        if r.returncode:
            return
        key, line = r.stdout.splitlines()
        t = waiting[int(line.split("\t")[0])][1]
        option = next((o for o in t["menu"]["options"] if o["n"] == key), None) if t["here"] else None
        if not key or (option and option["other"]):  # its own window has the box to type in
            return go(t["sock"], t["n"])
        if option:
            answer = {"text": key, "enter": False, "menu": t["menu"]}
            if t.get("provider", "claude") != "claude":
                answer.update(provider=t["provider"], session=t["session"])
            res = gateway(f"/sessions/{t['sock']}/{t['n']}/send", answer)
            if not res.get("error"):
                answered[t["sock"], t["n"]] = t["menu"]
            print(res.get("error") or f"{option['label']}. Looking for the next one…")
            time.sleep(1.5)


def pick():
    order = ["Needs you", "Review", "Running", "Queued"]
    cs = sorted((x for x in cards() if x["column"] in order), key=lambda x: order.index(x["column"]))
    lines = "\n".join(f"{x['id']}\t{x['column']:9}  {x['project'] or '—':22}  {x['task']}" for x in cs)
    r = subprocess.run(["fzf", "--prompt=card> ", "--delimiter=\t", "--with-nth=2",
                        "--header=enter: jump to its session, or start it if queued"],
                       input=lines, capture_output=True, text=True)
    if not r.stdout.strip():
        return
    card = next(x for x in cs if x["id"] == r.stdout.split("\t")[0])
    res = gateway("/board/start" if card["column"] == "Queued" else "/board/open", {"id": card["id"]})
    if res.get("error"):
        print(res["error"])
        return any_key()
    go(res["sock"], res["n"])


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:2] == ["add", "--by"] and len(args) >= 5:
        print(add(args[3], " ".join(args[4:]), by=args[2])["id"])
    elif args[:1] == ["add"] and len(args) >= 3:
        print(add(args[1], " ".join(args[2:]))["id"])
    elif args[:1] == ["move"] and len(args) in (3, 4) and args[2] in COLUMNS:
        lane = {"lane": str(Path(args[3]).relative_to(LANES)), "started": int(time.time())} if len(args) == 4 else {}
        move(args[1], args[2], **lane) or sys.exit(f"No card {args[1]}.")
    elif args[:1] == ["note"] and len(args) == 3:
        note(args[1], args[2]) or sys.exit(f"No card {args[1]}.")
    elif args[:1] == ["remove"] and len(args) == 2:
        remove(args[1])
    elif args[:1] == ["pick"]:
        pick()
    elif args[:1] == ["ask"]:
        ask()
    elif not args:
        show()
    else:
        sys.exit(__doc__)
