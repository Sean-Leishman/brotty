"""Search finds what was said by its words and prefixes, keeps up with the transcripts, and (where the model's packages are)
finds it by meaning. On throwaway transcripts, read by the real parser.

Run: python3 gateway/test_search.py
With the search by meaning: uv run --no-project --with faster-whisper python gateway/test_search.py
"""
import functools, json, os, sqlite3, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
tmp = tempfile.TemporaryDirectory()
ROOT = Path(tmp.name) / "projects"
os.environ.setdefault("XDG_CACHE_HOME", str(Path.home() / ".cache"))
os.environ.update(HOME=tmp.name, CODEX_HOME=tmp.name + "/.codex", XDG_DATA_HOME=tmp.name + "/data")
os.environ.pop("PI_CODING_AGENT_SESSION_DIR", None)
import providers, search, server

search.DB = Path(tmp.name) / "cache/search.db"  # not by XDG_CACHE_HOME: the model is looked for there too


dumps = functools.partial(json.dumps, separators=(",", ":"))  # as Claude Code writes them


def line(role, content, minute, cwd="/p/shop"):
    return dumps({"type": role, "message": {"content": content}, "cwd": cwd, "timestamp": f"2026-12-26T10:{minute:02}:00Z"}) + "\n"


def claude(text, minute, **k):
    return line("assistant", [{"type": "text", "text": text}], minute, **k)


def title(kind, text):
    return dumps({"type": f"{kind}-title", f"{kind}Title": text}) + "\n"


def write(sid, *lines, mode="w"):
    p = ROOT / "x" / f"{sid}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open(mode) as f:
        f.writelines(lines)
    return p


def found(q, how=search.find):
    search.read(ROOT, server.parse_transcript)
    return [t["sid"] for t in how(q, lambda cwd: Path(cwd).name)]


def test_words_and_prefixes():
    write("till", line("user", "why does the till print twice?", 1), claude("The receipt printer retries when agent-lane is slow.", 2), title("ai", 'The "till"'),
          line("assistant", [{"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": "/p/shop/src/till_100%.py", "old_string": "a", "new_string": "b"}}], 3),
          line("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "xylophone"}], 4))
    write("boat", line("user", "print the harbour chart", 5, cwd="/p/boat"), claude("The till for the printer is empty.", 6, cwd="/p/boat"))
    everything = ["boat", "till"]
    for q, sids in {"print": everything, "PRINT twi": ["till"], "receipt chart": [], "you: print": everything, "you:harbour": ["boat"], "claude: harbour": [],
                    '"the till"': everything, '"till the"': [], "till -receipt": ["till", "boat"][::-1], "print -harbour": everything, "agent-lane": ["till"], "in:boat print": ["boat"],
                    "in:till printer": ["till"], "file:till_": ["till"], "file:100%": ["till"], "file:l_1%0": [], "file:till chart": [], "in:boat": ["boat"], "xylophone": [],
                    "": [], '"': [], "-": [], "you:": everything, "a AND (": [], "NOT": []}.items():
        assert found(q) == sids, (q, found(q))
    [t] = search.find("receipt", lambda cwd: "P")
    assert (t["title"], t["project"], t["hits"][0]["who"], t["hits"][0]["text"].split(" printer")[0]) == ('The "till"', "P", "claude", "The \2receipt\3"), t
    assert search.talk("till", str)["messages"][0]["at"] == "2026-12-26T10:01:00Z"
    assert [m["role"] for m in search.talk("till", str)["messages"]] == ["you", "claude"] and search.talk("nobody", str) is None
    assert oct(search.DB.stat().st_mode)[-3:] == "600"


def test_keeps_up_with_the_transcripts():
    p, half = write("till", title("custom", "Shop"), title("ai", "Something else"), mode="a"), claude("A walrus called.", 9)
    write("till", half[:40], mode="a")
    assert found("walrus") == []
    write("till", half[40:], mode="a")
    assert found("walrus") == ["till"] and search.find("walrus", str)[0]["title"] == "Shop"
    write("till", dumps({"type": "attachment", "attachment": {"type": "queued_command", "prompt": "mind the ostrich", "origin": {"kind": "human"}}}) + "\n",
          line("user", '<pasted_content id="1">\na flamingo\n</pasted_content id="1">', 9), mode="a")  # said while Claude worked, and pasted
    assert found("you:ostrich") == found("you:flamingo") == ["till"]
    write("till", claude("Only this.", 1))
    assert found("walrus") == [] and found("only this") == ["till"]
    p.unlink()
    assert found("only this") == []


def test_history_separates_providers_and_ignores_private_context():
    sid = "00000000-0000-4000-8000-000000000001"
    folder = providers.HOME / "sessions/2026/12/28"
    folder.mkdir(parents=True)
    log = folder / f"rollout-test-{sid}.jsonl"
    def event(kind, text):
        return dumps({"type": "event_msg", "timestamp": "2026-12-28T11:00:00Z",
                      "payload": {"type": "item_completed", "item": {"type": kind, "content": [{"text": text}]}}}) + "\n"
    log.write_text(dumps({"type": "session_meta", "payload": {"cwd": "/p/shop", "id": sid}}) + "\n"
                   + event("UserMessage", "find parcels") + event("Reasoning", "private parcels") + event("AgentMessage", "found parcels"))
    pi = providers.PI / "--p-shop--"
    pi.mkdir(parents=True)
    (pi / f"time_{sid}.jsonl").write_text("\n".join(dumps(entry) for entry in [
        {"type": "session", "cwd": "/p/shop", "id": sid},
        {"type": "model_change", "id": "model", "modelId": "test-pi"},
        {"type": "thinking_level_change", "id": "level", "parentId": "model", "thinkingLevel": "medium"},
        {"type": "message", "id": "m", "parentId": "level", "timestamp": "2026-12-28T12:00:00Z",
         "message": {"role": "assistant", "content": [{"type": "text", "text": "sorted the parcels"}]}}]) + "\n")
    providers.OPEN_DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(providers.OPEN_DB) as db:
        db.executescript("""create table session(id, directory, title, time_updated, parent_id);
            create table message(id, session_id, data, time_created);
            create table part(id, message_id, data, time_created);
            insert into session values ('ses_123', '/p/shop', 'Packing', 1, null);
            insert into message values ('m','ses_123','{"role":"assistant","modelID":"test-open","variant":"high"}', 1);
            insert into part values ('p','m','{"type":"text","text":"sent parcels"}', 1);""")
    assert found("parcels") == ["pi-" + sid, "codex-" + sid, "opencode-ses_123"]
    assert found("codex:parcels") == ["codex-" + sid] and not found("private parcels")
    assert found("pi:parcels") == ["pi-" + sid] and found("opencode:parcels") == ["opencode-ses_123"]
    assert search.folder("opencode-ses_123") == "/p/shop"
    for agent, screen, model, effort in [("pi", "sorted the parcels", "test-pi", "medium"), ("opencode", "sent parcels", "test-open", "high")]:
        _, [message] = providers.conversation(agent, "", "/p/shop", "Packing", screen, server.read_chat)
        assert (message["model"], message["effort"]) == (model, effort)


def test_same_title_and_reply_need_a_distinct_prompt():
    with sqlite3.connect(providers.OPEN_DB) as db:
        db.executescript("""insert into session values ('ses_456', '/p/shop', 'Packing', 2, null);
            insert into message values ('n','ses_456','{"role":"user"}', 1);
            insert into part values ('q','n','{"type":"text","text":"check postcode"}', 1);
            insert into message values ('o','ses_456','{"role":"assistant"}', 2);
            insert into part values ('r','o','{"type":"text","text":"sent parcels"}', 2);""")
    def showing(screen):
        return providers.conversation("opencode", "", "/p/shop", "OC | Packing", screen, server.read_chat)[0]
    assert not showing("sent parcels")
    assert showing("┃ check postcode\nsent parcels") == "opencode-ses_456"


def test_service_notice_keeps_claudes_last_model():
    p = server.transcript_path("/p/shop", "notice")
    p.parent.mkdir(parents=True)
    def reply(model, text):
        return dumps({"type": "assistant", "perTurnEffort": "medium", "message": {"model": model, "content": text}}) + "\n"
    p.write_text(line("user", "Ship", 1) + reply("test-opus", "Packing")
                 + line("user", [{"type": "tool_result", "content": "x" * 500_000}], 2) + reply("<synthetic>", "Limit reached"))
    last = server.transcript_tail("/p/shop", "notice")
    assert (last["text"], last["model"], last["effort"]) == ("Limit reached", "test-opus", "medium")
    assert last["sent"] == "2026-12-26T10:01:00Z"


def test_work_time_arriving_after_the_reply():
    p = server.transcript_path("/p/shop", "timing")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(line("user", "Ship", 1) + claude("Checking", 2) + claude("Shipped", 3))
    messages = server.chat_messages("/p/shop", "timing")
    assert messages[0]["at"] == "2026-12-26T10:01:00Z" and "duration" not in messages[-1]
    with p.open("a") as f:
        f.write(dumps({"type": "system", "subtype": "turn_duration", "durationMs": 112500}) + "\n")
    assert [m.get("duration") for m in server.chat_messages("/p/shop", "timing")] == [None, None, 112500]
    assert server.transcript_tail("/p/shop", "timing")["duration"] == 112500


def test_briefing_includes_only_the_latest_agent_update_in_the_window():
    write("dispatch", claude("Started packing", 1), claude("Packed the parcel", 2), line("user", "Thanks", 3))
    search.read(ROOT, server.parse_transcript)
    from datetime import datetime
    def reports(minute):
        start = datetime.fromisoformat(f"2026-12-26T10:0{minute}:00+00:00").timestamp()
        return [r["text"] for r in search.briefing(start, lambda cwd: "Shop") if r["sid"] == "dispatch"]
    assert reports(1) == ["Packed the parcel"] and reports(3) == []


def test_meaning():
    write("cat", line("user", "my kitten won't eat her food", 1))
    write("car", line("user", "the engine makes a rattling noise", 2, cwd="/p/car"))
    search.read(ROOT, server.parse_transcript)
    while search.learn():
        pass
    assert found("pet has no appetite", search.like) == ["cat"], found("pet has no appetite", search.like)
    assert found("car engine trouble", search.like)[0] == "car" and found("car engine trouble in:cat", search.like) == found("claude: car engine trouble", search.like) == []


for name, test in list(globals().items()):
    if name.startswith("test_") and (name != "test_meaning" or search.MEANING):
        test()
print("ok")
