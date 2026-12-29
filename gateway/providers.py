"""Session storage and terminal layouts for Codex, Pi and OpenCode."""
import functools, json, os, re, sqlite3
from contextlib import closing
from pathlib import Path

import review

HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
CODEX_REASONING_FOOTERS = ("enter default · s session · esc back", "enter apply · s session · esc back")


@functools.lru_cache(maxsize=256)
def main_thread(path):
    with path.open("rb") as f:
        meta = json.loads(f.readline())["payload"]
    return not meta.get("parent_thread_id") and meta.get("thread_source", "user") == "user"


def agent_process(command, pid):
    """tmux can report the npm launcher instead of its foreground Codex child."""
    if command not in (*AGENTS[1:], "node"):
        return command, pid
    try:
        group = Path("/proc", pid, "stat").read_text().rsplit(")", 1)[1].split()[5]
        if command != "node":
            return command, group
        proc = Path("/proc", group)
        script = (proc / "cmdline").read_bytes().split(b"\0")[1]
        if os.path.basename(script) in (b"codex", b"codex.js"):
            children = (proc / "task" / group / "children").read_text().split()
            matches = [p for p in children if Path("/proc", p, "exe").readlink().name == "codex" and os.getpgid(int(p)) == int(group)]
            if len(matches) == 1:
                return "codex", matches[0]
    except (OSError, IndexError):
        pass
    return command, pid


def rollout(pid, cwd, title):
    """The foreground CLI can also hold a guardian's and subagents' files. With a shared daemon
    the CLI holds none, so require an unambiguous match for the displayed name in this directory."""
    try:
        files = set()
        for fd in Path("/proc", pid, "fd").iterdir():
            try:
                path = fd.readlink()
            except OSError:
                continue
            if path.is_relative_to(HOME / "sessions") and path.match("rollout-*.jsonl") and main_thread(path):
                files.add(path)
        if len(files) == 1:
            return files.pop()
    except (OSError, ValueError, KeyError):
        pass
    name = re.sub(r"^[\u2800-\u28ff] ", "", title).rsplit(" | ", 1)[0]
    if not name or name == Path(cwd).name:
        return None
    try:
        with closing(sqlite3.connect((HOME / "state_5.sqlite").as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            rows = db.execute("SELECT rollout_path FROM threads WHERE cwd=? AND name=? AND thread_source='user' AND archived=0 LIMIT 2",
                              (cwd, name)).fetchall()
        if len(rows) == 1:
            path = Path(rows[0][0])
            if path.is_relative_to(HOME / "sessions") and path.is_file():
                return path
    except sqlite3.Error:
        pass


def messages(event):
    # Completed items exclude injected instructions, tool results and private reasoning.
    if event.get("type") != "event_msg":
        return
    payload = event["payload"]
    item = payload.get("item", {}) if payload.get("type") == "item_completed" else {}
    kind = item.get("type")
    if kind in ("UserMessage", "AgentMessage"):
        text = "\n".join(c["text"] for c in item["content"] if c.get("text"))
        if text:
            yield {"role": "you" if kind == "UserMessage" else "codex", "text": text}
    elif kind == "CommandExecution":
        cmd = item["command"]
        yield {"role": "tool", "text": "Run · " + " ".join((cmd[-1] if isinstance(cmd, list) else cmd).split())[:120]}
    elif kind == "FileChange" and item.get("status") == "completed":
        for i, (file, change) in enumerate(item["changes"].items()):
            hunks = review.hunks(change.get("unified_diff", ""))
            if change["type"] in ("add", "delete"):
                sign = "+" if change["type"] == "add" else "-"
                hunks = [{"old": int(sign == "-"), "new": int(sign == "+"), "at": "",
                          "lines": [sign + l for l in change["content"].splitlines()]}]
            yield {"role": "tool", "text": "Edit · " + Path(file).name,
                   "edit": edit(f"{item['id']}_{i}", file, hunks)}
    elif payload.get("type") in ("user_message", "agent_message") and payload.get("message"):
        yield {"role": "you" if payload["type"] == "user_message" else "codex", "text": payload["message"]}


def codex_menu(screen):
    """Only offer choices if their question and confirmation hint are both visible."""
    lines = screen.strip().splitlines()
    if not lines:
        return None
    footer = lines[-1].strip()
    picker = footer == "enter select · esc back"
    reasoning_picker = footer in CODEX_REASONING_FOOTERS
    if picker:
        heading = (r"(?:Select Model and Effort|Select Reasoning Level for \S.*|Update Model Permissions"
                   r"|Select a review preset|Where should the new conversation run\?)$")
    elif reasoning_picker:
        heading = r"(?:Select Reasoning Level for \S.*|Advanced Reasoning)$"
    elif re.search(r"enter (?:continue|to confirm|to submit).*esc", footer, re.I):
        heading = r"(?:Folder access$|Would you like to (?:run|make|allow)|Do you want to (?:run|allow))"
    else:
        return None
    start = next((i for i in reversed(range(len(lines))) if re.match(
        heading, lines[i].strip())), None)
    if start is None:
        return None
    model_picker = lines[start].strip() == "Select Model and Effort"
    options, selected, text = [], None, []
    previous = None if model_picker else 0
    scrollable = False
    for line in lines[start:-1]:
        if (model_picker or reasoning_picker) and line.strip() in ("↑", "↓", "↑↓"):
            scrollable = model_picker
            continue
        if m := re.fullmatch(r"\s*(›\s*)?(\d+)\.\s+(.+)", line):
            number = int(m[2])
            if number < 1 or (previous is not None and number != previous + 1):
                return None
            marked, label = m[1], m[3]
        elif model_picker and previous is not None and previous >= 9 and (m := re.fullmatch(r"(›| ) {5}(\S.*)", line)):
            # Codex only labels the first nine models with numeric shortcuts.
            number, marked, label = previous + 1, m[1] == "›", m[2]
        else:
            if options and line.strip():
                options[-1]["label"] += " " + line.strip()
            else:
                text.append(line.strip())
            continue
        previous = number
        if marked:
            if selected:
                return None
            selected = str(number)
        options.append({"n": str(number), "label": label, "checked": None, "other": False})
    if selected and len(options) > 1:
        return {"text": "\n".join(text).strip(), "options": options, "whole": True, "submit": None, "selected": selected,
                **({"scrollable": True} if scrollable else {})}


def read(line):
    if not any(key in line for key in (b'"item_completed"', b'"user_message"', b'"agent_message"')):
        return []
    try:
        event = json.loads(line)
        return [{**m, "at": event.get("timestamp")} for m in messages(event)]
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return []


def codex_box(ansi, cursor, codes):
    """None for a dialog, empty string for the dim suggestion. Only the live composer owns the cursor."""
    raw = ansi.splitlines()
    lines = [codes.sub("", line).rstrip() for line in raw]
    if cursor >= len(lines):
        return None
    start = next((i for i in range(cursor, -1, -1) if lines[i].startswith(("›", "»"))), None)
    if start is None or not start or lines[start - 1].strip("─ "):
        return None
    end = next((i for i in range(cursor + 1, len(lines)) if not lines[i].strip("─ ")), None)
    if end is None or end <= cursor or end < len(lines) - 5:
        return None
    if "\x1b[2m" in raw[start] and end == start + 1:
        return ""
    return "\n".join([lines[start][2:], *(l[2:] for l in lines[start + 1:end])])


def session_id(path):
    return "codex-" + path.stem[-36:]


def codex_settings(sid, screen):
    # A new thread has a footer before Codex creates its database record.
    for line in reversed(screen.splitlines()[-5:]):
        if m := re.match(r"\s*(gpt-[\w.-]+(?: [\w.-]+)?) (minimal|low|medium|high|xhigh|max|ultra|persistent)\s+·", line, re.I):
            return m[1], m[2]
    if sid:
        try:
            with closing(sqlite3.connect((HOME / "state_5.sqlite").as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
                return db.execute("select model, reasoning_effort from threads where id=?", (sid.removeprefix("codex-"),)).fetchone() or (None, None)
        except sqlite3.Error:
            pass
    return None, None


def reviewer():
    # Only offer a model advertised by this machine's CLI with high effort.
    try:
        models = review.load(HOME / "models_cache.json", {}).get("models", [])
        choices = (m for m in models if m.get("visibility") == "list" and m.get("slug")
                   and any(level.get("effort") == "high" for level in m.get("supported_reasoning_levels", [])))
        return min(choices, key=lambda m: m.get("priority", 1000), default={}).get("slug")
    except (AttributeError, TypeError):
        return None


AGENTS = ("claude", "codex", "opencode", "pi")
PI = Path(os.environ.get("PI_CODING_AGENT_SESSION_DIR") or Path.home() / ".pi/agent/sessions")
OPEN_DB = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "opencode/opencode.db"


def edit(key, path, hunks):
    made = [l[0] for h in hunks for l in h["lines"]]
    return {"id": re.sub(r"\W", "_", key), "file": path, "hunks": hunks,
            "added": made.count("+"), "removed": made.count("-")}


def pi_messages(path):
    # /tree can leave multiple branches in one file. Follow the last entry back to its parents.
    entries = {}
    with path.open("rb") as f:
        for line in f:
            if line.endswith(b"\n"):
                e = json.loads(line)
                entries[e["id"]] = e
    branch = []
    key = next(reversed(entries), None)
    while key in entries:
        e = entries.pop(key)
        branch.append(e)
        key = e.get("parentId")
    results = {m["toolCallId"]: m for e in branch if (m := e.get("message", {})).get("role") == "toolResult" and not m.get("isError")}
    model = effort = None
    for e in reversed(branch):
        if e.get("type") == "model_change":
            model = e.get("modelId")
        if e.get("type") == "thinking_level_change":
            effort = e.get("thinkingLevel")
        m = e.get("message", {})
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        content = m["content"]
        for part in content if isinstance(content, list) else [{"type": "text", "text": content}]:
            if part["type"] == "text":
                yield {"role": "you" if role == "user" else "pi", "text": part["text"], "at": e["timestamp"],
                       "model": m.get("model") or model, "effort": effort}
            elif part["type"] == "toolCall":
                result = results.get(part["id"])
                patch = (result.get("details") or {}).get("patch", "") if result else ""
                yield tool(part["name"], part.get("arguments", {}), e["timestamp"], part["id"] if result else None, patch)


def tool(name, args, at, key, patch):
    path = args.get("path") or args.get("filePath")
    m = {"role": "tool", "text": f"{name} · {path or args.get('command', '')}"[:160], "at": at}
    if key and path and name in ("write", "edit"):
        m["file"] = path
        if isinstance(patch, str) and (hunks := review.hunks(patch)):
            m["edit"] = edit(key, path, hunks)
    return m


def open_sessions(cwd=None):
    if not OPEN_DB.is_file():
        return []
    with closing(sqlite3.connect(OPEN_DB.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("select id, directory, title, time_updated from session where parent_id is null and (? is null or directory=?)",
                          (cwd, cwd)).fetchall()


def open_messages(sid):
    with closing(sqlite3.connect(OPEN_DB.as_uri() + "?mode=ro", uri=True)) as db:
        for role, model, variant, data, at in db.execute("""select json_extract(m.data,'$.role'),
                coalesce(json_extract(m.data,'$.modelID'),json_extract(m.data,'$.model.modelID')),
                coalesce(json_extract(m.data,'$.variant'),json_extract(m.data,'$.model.variant')), p.data,
                strftime('%Y-%m-%dT%H:%M:%fZ', p.time_created/1000.0, 'unixepoch')
                from message m join part p on m.id=p.message_id where m.session_id=?
                order by m.time_created,m.id,p.time_created,p.id""", (sid,)):
            d = json.loads(data)
            if d["type"] == "text" and not d.get("synthetic") and not d.get("ignored") and role in ("assistant", "user"):
                yield {"role": "you" if role == "user" else "opencode", "text": d["text"], "at": at, "model": model, "effort": variant}
            elif d["type"] == "tool":
                state = d["state"]
                key = d.get("callID") if state["status"] == "completed" else None
                yield tool(d["tool"], state.get("input", {}), at, key, (state.get("metadata") or {}).get("diff", ""))


@functools.lru_cache(maxsize=64)
def pi_chat(path, modified):
    return list(pi_messages(path))


def conversation(agent, pid, cwd, title, screen, read_chat):
    """Leave an ambiguous pane unlinked, even when one conversation is newer."""
    try:
        if agent == "codex":
            path = rollout(pid, cwd, title)
            return (session_id(path), read_chat(path)) if path else ("", [])
        name = title.removeprefix("OC | ")
        if agent == "pi":
            folder = PI / ("--" + re.sub(r"[/:\\]", "-", cwd.lstrip("/")) + "--")
            candidates = [(p.stem.split("_", 1)[1], pi_chat(p, p.stat().st_mtime_ns)) for p in folder.glob("*_*.jsonl")]
        else:
            candidates = [(sid, list(open_messages(sid))) for sid, _, label, _ in open_sessions(cwd)
                          if name == "OpenCode" or name == label or (len(name) >= 16 and label.startswith(name.rstrip("….")))]
        if len(candidates) != 1 or agent == "pi" or name == "OpenCode":
            visible = {l.strip(" ┃") for l in screen.splitlines()}
            # A common assistant reply (or a menu label) can occur in many sessions.
            for role in ("you", agent):
                matches = [(sid, msgs) for sid, msgs in candidates if any(
                    line in visible or (len(line) >= 32 and line[:32] in screen)
                    for m in reversed(msgs) if m["role"] == role for line in map(str.strip, m["text"].splitlines())
                    if len(line) >= (4 if role == "you" else 16) or (role == "you" and line == m["text"]))]
                if matches:
                    break
            candidates = matches
        if len(candidates) == 1:
            sid, msgs = candidates[0]
            return agent + "-" + sid, msgs
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error):
        pass
    return "", []


def menu(agent, screen, ansi=""):
    if agent == "codex":
        return codex_menu(screen)
    if agent == "pi":
        blocks = re.split(r"^─{5,}.*$", screen, flags=re.M)
        if len(blocks) < 3:
            return None
        lines = blocks[-2].strip().splitlines()
        if not lines or not re.search("enter (?:to )?select.*esc", lines[-1], re.I):
            return None
        groups = re.split(r"\n\s*\n", "\n".join(lines[:-1]).strip("\n"))
        if len(groups) >= 2:
            labels = [l.strip() for l in groups[-1].splitlines()]
            selected = next((i for i, l in enumerate(labels) if l.startswith("→ ")), None)
            if selected is not None:
                labels[selected] = labels[selected][2:]
                return choices("\n".join(groups[:-1]).strip(), labels, selected)
    if agent == "opencode" and "△ Permission required" in screen:
        prompt = screen[screen.rindex("△ Permission required"):]
        labels = ["Allow once", "Allow always", "Reject"]
        row = next((l for l in ansi.splitlines() if all(label in l for label in labels)), "")
        if "enter confirm" in prompt and all(label in prompt for label in labels):
            # Only the focused choice has a background colour of its own.
            picked = re.search(r"\x1b\[48;[\d;]+m \x1b\[38;[\d;]+m(Allow once|Allow always|Reject)", row)
            text = "\n".join(l.strip(" ┃") for l in prompt.partition("Allow once")[0].splitlines()).strip()
            return choices(text, labels, labels.index(picked[1]) if picked else -1)


def choices(text, labels, selected):
    return {"text": text, "whole": True, "submit": None, "selected": str(selected + 1),
            "options": [{"n": str(i + 1), "label": label, "checked": None, "other": False} for i, label in enumerate(labels)]}


def input_box(agent, ansi, cursor, codes):
    if agent == "codex":
        return codex_box(ansi, cursor, codes)
    lines = codes.sub("", ansi).splitlines()
    if cursor >= len(lines):
        return None
    if agent == "pi":
        end = len(lines) - 3
        if end <= 0 or not lines[end].startswith("───") or cursor >= end:
            return None
        start = next((i for i in range(cursor-1, -1, -1) if lines[i].startswith("──")), None)
        if start is not None:
            return "\n".join(lines[start+1:end]).strip()
    elif agent == "opencode":
        end = next((i for i in range(cursor+1, len(lines)) if "╹▀▀" in lines[i]), None)
        if not end or "┃" not in lines[cursor] or "Permission required" in ansi:
            return None
        start = cursor
        while start and "┃" in lines[start-1]:
            start -= 1
        text = "\n".join(l.partition("┃")[2].strip() for l in lines[start:end-1]).strip()
        return "" if text.startswith("Ask anything…") else text
