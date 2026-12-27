"""Search finds what was said by its words and prefixes, keeps up with the transcripts, and (where the model's packages are)
finds it by meaning. On throwaway transcripts, read by the real parser.

Run: python3 gateway/test_search.py
With the search by meaning: uv run --no-project --with faster-whisper python gateway/test_search.py
"""
import functools, json, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
tmp = tempfile.TemporaryDirectory()
ROOT = Path(tmp.name) / "projects"
import search, server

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
