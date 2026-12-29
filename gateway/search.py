"""Search in coding agent conversations, open or closed.

All the words must be in one message; the last characters of each may be missing. Prefixes narrow it:

    you:  claude:  codex:  opencode:  pi:  only what that participant said
    in:brotty           only conversations whose project or title has this in it
    file:server.py      only conversations that edited such a file
    "two words"  -word  exactly these, one after the other; without this word

`like` finds messages by what they mean, with a small model that runs here (nothing leaves the machine). It needs
onnxruntime, tokenizers and huggingface-hub, which voice brings too; without them there's only the search by word.
The index is a cache: delete it and it's made again.
"""
import contextlib, functools, importlib.util, json, os, re, sqlite3, threading, time
from pathlib import Path

import providers

READS = 2  # raise it when there's more to read in a transcript than before: the index is then made again
DB = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "brotty/search.db"
MEANING = all(importlib.util.find_spec(m) for m in ("onnxruntime", "tokenizers", "huggingface_hub"))
# The best of the small models tried on 44 questions about real conversations, and the smallest: 23 MB.
MODEL, REVISION = "Xenova/all-MiniLM-L6-v2", "751bff37182d3f1213fa05d7196b954e230abad9"
PIECE = 1000   # characters the model reads at once, about its limit of 256 word parts
SHORT = 25     # "yes", "go on": they mean nothing on their own
SHOWN = 30     # conversations in an answer
LIKE = 8       # and in one by meaning
NEAR = 0.34    # how alike two texts must be, of 1: nonsense gets up to 0.33, and 43 of the 44 right answers more than this
SCHEMA = """
create table if not exists talks(sid text primary key, file text, done int, cwd text, title text, named int, at text);
create virtual table if not exists said using fts5(text, sid unindexed, who unindexed, at unindexed, tokenize="unicode61");
create table if not exists edits(sid text, file text, at text, primary key(sid, file));
create table if not exists meant(said int, piece text, vec blob);
create index if not exists meant_said on meant(said);
"""


@contextlib.contextmanager
def index():
    """The index, in one transaction: another gateway may be reading the same transcripts into it."""
    DB.parent.mkdir(parents=True, exist_ok=True)
    DB.touch(mode=0o600)
    db = sqlite3.connect(DB, timeout=60, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("pragma journal_mode=wal")
        db.executescript(SCHEMA)
        db.execute("begin immediate")
        if db.execute("pragma user_version").fetchone()[0] != READS:
            for table in ("meant", "said", "edits", "talks"):
                db.execute(f"delete from {table}")
            db.execute(f"pragma user_version = {READS}")
        yield db
        db.execute("commit")
    finally:
        db.close()


def forget(db, sid):
    db.execute("delete from meant where said in (select rowid from said where sid = ?)", (sid,))
    for table in ("said", "edits", "talks"):
        db.execute(f"delete from {table} where sid = ?", (sid,))


def read(root, parse):
    """Take in what the transcripts under `root` have gained since last time. `parse` is server.parse_transcript."""
    with index() as db:
        known, there = {r["file"]: r for r in db.execute("select * from talks")}, set()
        for p in [*root.glob("*/*.jsonl"), *(providers.HOME / "sessions").glob("*/*/*/rollout-*.jsonl")]:
            try:
                size = p.stat().st_size
            except OSError:
                continue  # deleted since the listing
            there.add(str(p))
            t = known.get(str(p))
            if t and size == t["done"]:
                continue
            if t and size < t["done"]:  # rewritten: start again
                forget(db, t["sid"])
                t = None
            take_in(db, p, t, parse)
        for p in providers.PI.glob("*/*_*.jsonl"):
            file = str(p)
            there.add(file)
            try:
                size = p.stat().st_size
                if file in known and known[file]["done"] == size:
                    continue
                with p.open("rb") as f:
                    meta = json.loads(f.readline())
                index_messages(db, "pi-" + meta["id"], file, size, meta["cwd"], None, list(providers.pi_messages(p)))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
        try:
            for key, cwd, title, updated in providers.open_sessions():
                sid = "opencode-" + key
                there.add(sid)
                if sid not in known or updated != known[sid]["done"]:
                    index_messages(db, sid, sid, updated, cwd, title, list(providers.open_messages(key)))
        except (sqlite3.Error, ValueError, KeyError, TypeError, AttributeError):
            there.update(file for file in known if file.startswith("opencode-"))
        for file in known.keys() - there:  # Claude Code deletes old conversations, and so do we
            forget(db, known[file]["sid"])


def index_messages(db, sid, file, done, cwd, title, messages):
    forget(db, sid)
    at = ""
    for m in messages:
        at = m["at"]
        if m.get("file"):
            db.execute("insert or replace into edits values(?, ?, ?)", (sid, m["file"], at))
        elif m["role"] != "tool":
            db.execute("insert into said values(?, ?, ?, ?)", (m["text"], sid, m["role"], at))
            title = title or " ".join(m["text"].split())[:80]
    db.execute("insert or replace into talks values(?, ?, ?, ?, ?, 0, ?)", (sid, file, done, cwd, title, at))


def take_in(db, p, t, parse):
    is_codex = p.is_relative_to(providers.HOME / "sessions")
    sid, done = providers.session_id(p) if is_codex else p.stem, t["done"] if t else 0
    cwd, title, named, at = (t["cwd"], t["title"], t["named"], t["at"]) if t else (None, None, 0, "")
    with p.open("rb") as f:
        f.seek(done)
        for line in f:
            if not line.endswith(b"\n"):
                break  # still being written
            done += len(line)
            if is_codex:
                if not cwd:
                    try:
                        if not providers.main_thread(p):
                            return
                        cwd = json.loads(line)["payload"]["cwd"]
                    except (ValueError, KeyError):
                        return
                messages = providers.read(line)
                if not messages:
                    continue
                at = json.loads(line).get("timestamp", at)
            else:
                if m := re.match(rb'\{"type":"(ai|custom)-title"', line):
                    if m[1] == b"custom" or not named:  # the name you gave it stays
                        title, named = json.loads(line)[f"{m[1].decode()}Title"], m[1] == b"custom"
                    continue
                # Most of a transcript is what tools returned, which nobody searches for.
                if not re.search(rb'"type":"(user|assistant|queued_command)"', line) or b'"type":"tool_result"' in line:
                    continue
                text = line.decode(errors="replace")
                at = m[1] if (m := re.search(r'"timestamp":"([^"]+)"', text)) else at
                cwd = cwd or ((m := re.search(r'"cwd":"([^"]+)"', text)) and m[1])
                messages = parse([text], True)
            for said in messages:
                if "edit" in said:
                    db.execute("insert or replace into edits values(?, ?, ?)", (sid, said["edit"]["file"], at))
                elif said["role"] != "tool":
                    db.execute("insert into said values(?, ?, ?, ?)", (said["text"], sid, said["role"], at))
                    title = title or " ".join(said["text"].split())[:80]
    db.execute("insert or replace into talks values(?, ?, ?, ?, ?, ?, ?)", (sid, str(p), done, cwd, title, named, at))


# --- what you typed ----------------------------------------------------------------------
def asked(q):
    """(the words, as FTS5 wants them; the plain words; who; in; file) of a search."""
    words, plain, who, within, file, nots = [], [], None, None, None, []
    for minus, prefix, exact, word in re.findall(r'(-?)(?:(you|claude|codex|opencode|pi|in|file):)?(?:"([^"]*)"?|([^\s"]*))', q):
        value = exact or word
        if prefix in ("you", *providers.AGENTS):
            who = prefix
        elif prefix:
            within, file = (value or within, file) if prefix == "in" else (within, value or file)
            continue
        if not re.search(r"[^\W_]", value):
            continue
        quoted = '"' + value.replace('"', "") + '"'
        if minus:
            nots.append(quoted)
        else:
            words.append(quoted if exact else quoted + "*")
            plain.append(value)
    match = " ".join(words) + "".join(f" NOT {n}" for n in nots) if words else ""
    return match, plain, who, within, file


def pick_talks(db, place, within, file):
    """The conversations a search is about: {sid: what the page shows of it}. `place` names a folder's project."""
    talks, place = {}, functools.cache(place)  # many conversations, few folders
    for t in db.execute("select * from talks where title is not null"):
        project = place(t["cwd"] or str(Path.home()))
        if not within or within.lower() in f"{project} {t['title']}".lower():
            talks[t["sid"]] = {"sid": t["sid"], "title": t["title"], "project": project, "at": t["at"], "hits": [], "more": 0}
    if file:
        edited = {}
        for r in db.execute("select * from edits where file like ? escape '\\' order by at desc", ("%" + re.sub(r"([%_\\])", r"\\\1", file) + "%",)):
            edited.setdefault(r["sid"], []).append(r["file"])
        talks = {s: {**t, "files": edited[s][:3]} for s, t in talks.items() if s in edited}
    return talks


def gather(talks, rows, each=3):
    """Messages put under their conversations, in the order the conversations first come up."""
    out = {}
    for sid, hit in rows:
        if sid not in talks or (sid not in out and len(out) == SHOWN):
            continue
        t = out.setdefault(sid, talks[sid])
        if len(t["hits"]) < each:
            t["hits"].append(hit)
        else:
            t["more"] += 1
    return list(out.values())


def find(q, place):
    """Conversations with a message that has all the words, newest first. Found words are between \\x02 and \\x03."""
    match, _, who, within, file = asked(q)
    if not (match or who or within or file):
        return []
    with index() as db:
        talks = pick_talks(db, place, within, file)
        if file and not match and not who:
            return sorted(talks.values(), key=lambda t: t["at"], reverse=True)[:SHOWN]
        where = " and ".join([*(["said match :match"] if match else []), *(["who = :who"] if who else [])]) or "1"
        shown = "snippet(said, 0, char(2), char(3), '…', 20)" if match else "substr(text, 1, 200)"
        return gather(talks, ((r["sid"], {"id": r["rowid"], "who": r["who"], "text": r["shown"], "at": r["at"]}) for r in db.execute(
            f"select rowid, sid, who, at, {shown} as shown from said where {where} order by at desc limit 3000", {"match": match, "who": who})))


def briefing(since, place):
    """The last agent update and edits per conversation, including ones closed overnight."""
    with index() as db:
        talks = pick_talks(db, place, None, None)
        rows = db.execute("""select sid, who, substr(text,1,600) as update_text, max(julianday(at)) as last
                             from said where who != 'you' and julianday(at) >= julianday(?, 'unixepoch')
                             group by sid order by last desc""", (since,))
        edits = dict(db.execute("select sid, count(*) from edits where julianday(at) >= julianday(?, 'unixepoch') group by sid", (since,)))
        return [{"sid": r["sid"], "project": talks[r["sid"]]["project"], "title": talks[r["sid"]]["title"],
                 "provider": r["who"], "text": r["update_text"], "files": edits.get(r["sid"], 0)}
                for r in rows if r["sid"] in talks]


def talk(sid, place):
    """One whole conversation, without what Claude did."""
    with index() as db:
        t = pick_talks(db, place, None, None).get(sid)
        return t and {**t, "messages": [dict(r) for r in db.execute("select rowid as id, who as role, text, at from said where sid = ? order by rowid", (sid,))]}


def folder(sid):
    with index() as db:
        t = db.execute("select cwd from talks where sid = ?", (sid,)).fetchone()
        return t and t["cwd"]


# --- by meaning --------------------------------------------------------------------------
model = {"run": None, "lock": threading.Lock()}


def vectors(texts):
    """What each text means, as a row of 384 numbers: the closer two rows, the closer the meaning."""
    import numpy as np
    with model["lock"]:
        if not model["run"]:
            import onnxruntime
            from huggingface_hub import hf_hub_download
            from tokenizers import Tokenizer
            words = Tokenizer.from_file(hf_hub_download(MODEL, "tokenizer.json", revision=REVISION))
            words.enable_truncation(256)
            words.enable_padding()
            how = onnxruntime.SessionOptions()
            how.intra_op_num_threads = 4
            how.enable_cpu_mem_arena = False  # else it keeps the most memory it ever needed
            model.update(words=words, run=onnxruntime.InferenceSession(hf_hub_download(MODEL, "onnx/model_quantized.onnx", revision=REVISION), how,
                                                                       providers=["CPUExecutionProvider"]).run)
        said = model["words"].encode_batch(texts)
    ids, mask = (np.array([getattr(e, k) for e in said], np.int64) for k in ("ids", "attention_mask"))
    out = model["run"](None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)})[0]
    out = (out * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
    return (out / np.linalg.norm(out, axis=1, keepdims=True)).astype(np.float16)


def pieces(text):
    """A long message in parts the model can take in, cut between sentences or lines where it can."""
    out = [""]
    for part in re.split(r"(?<=\n)|(?<=[.!?] )", text):
        for part in (part[i:i + PIECE] for i in range(0, len(part), PIECE)):
            if len(out[-1]) + len(part) > PIECE:
                out.append("")
            out[-1] += part
    return [p for p in out if len(p) >= SHORT] or [text[:PIECE]]


def learn():
    """Work out what the newest messages without a meaning yet mean; how many there were."""
    import numpy as np
    with index() as db:
        new = db.execute("select rowid, text from said where length(text) >= ? and rowid not in (select said from meant) order by at desc limit 64", (SHORT,)).fetchall()
    todo = sorted(((r["rowid"], p) for r in new for p in pieces(r["text"])), key=lambda x: len(x[1]))  # alike lengths together: less padding
    rows = [v for i in range(0, len(todo), 8) for v in vectors([p for _, p in todo[i:i + 8]])]
    with index() as db:
        db.executemany("insert into meant select ?1, ?2, ?3 where exists (select 1 from said where rowid = ?1)",  # not forgotten meanwhile
                       [(said, p, v.tobytes()) for (said, p), v in zip(todo, np.array(rows))])
    return len(new)


def like(q, place):
    """Conversations about the same thing as `q`, most alike first, each with the part that comes closest."""
    _, plain, who, within, file = asked(q)
    if not MEANING or not plain:
        return []
    import numpy as np
    with index() as db:
        talks = pick_talks(db, place, within, file)
        rows = [r for r in db.execute("select m.said, m.piece, m.vec, s.sid, s.who, s.at from meant m join said s on s.rowid = m.said")
                if r["sid"] in talks and who in (None, r["who"])]
    if not rows:
        return []
    near = np.frombuffer(b"".join(r["vec"] for r in rows), np.float16).reshape(len(rows), -1).astype(np.float32) @ vectors([" ".join(plain)])[0].astype(np.float32)
    best = {}
    for i in np.argsort(-near):
        r = rows[i]
        if near[i] < NEAR or len(best) == LIKE:
            break
        best.setdefault(r["sid"], {"id": r["said"], "who": r["who"], "text": r["piece"][:200], "at": r["at"]})
    return gather(talks, best.items())


def keep_up(root, parse):
    """Runs for as long as the gateway does."""
    os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)  # the first run takes minutes, so let everything else go first
    while True:
        try:
            read(root, parse)
            while MEANING and learn():
                pass
        except Exception as e:  # the disk is full, the model can't be fetched: search by word still works
            print("search:", e, flush=True)
        time.sleep(60)
