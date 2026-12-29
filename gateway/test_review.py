"""A diff shows every kind of change, a review goes to Claude and back once, and a file marked as reviewed comes back
when it changes. One commit or several can be picked, in git and in jj. Uses the real git, jj, tuicr and tuicr-popup, on
throwaway repositories and a throwaway home for the data.

Run: python3 gateway/test_review.py
"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
tmp = tempfile.TemporaryDirectory()
os.environ["XDG_DATA_HOME"] = tmp.name + "/data"
os.environ["JJ_CONFIG"] = tmp.name + "/jj.toml"
Path(tmp.name, "jj.toml").write_text('user = { name = "t", email = "t@t" }\n')
import review, server

REPO = Path(tmp.name).resolve() / "repo"


def git(*args):
    subprocess.run(["git", "-C", REPO, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


def files(base=""):
    return {f["path"]: f for f in review.read(REPO, base)["files"]}


def test_every_kind_of_change_shows():
    REPO.mkdir()
    git("init", "-q", "-b", "main")
    for name, text in {"sp ace.py": "a\nb\nc\n", "old.txt": "1\n2\n3\n4\n", "gone": "x\n", "link": "t\n", "bin": "\0"}.items():
        (REPO / name).write_text(text)
    git("add", "."); git("commit", "-qm", "first")
    assert review.read(REPO)["base"] == review.EMPTY_TREE and set(files()) == {"sp ace.py", "old.txt", "gone", "link", "bin"}
    # Lines that look like git's own headers, a file that became a link, and names git would put in quotes.
    (REPO / "sp ace.py").write_text("a\n-- x\ndiff --git a/q b/q\n@@ -1 +1 @@\nc")
    (REPO / "bin").write_bytes(b"\0\1")
    git("mv", "old.txt", "new.txt"); (REPO / "gone").unlink(); (REPO / "link").unlink(); (REPO / "link").symlink_to("/etc/passwd")
    (REPO / 'ta\tb "q"').write_text("tracked\n"); git("add", "-N", 'ta\tb "q"')
    (REPO / "é.txt").write_text("new\n"); (REPO / "secret").symlink_to("/etc/passwd")
    got = {p: (f["status"], [l for h in f["hunks"] for l in h["lines"]]) for p, f in files().items()}
    assert got == {
        "sp ace.py": ("modified", [" a", "-b", "-c", "+-- x", "+diff --git a/q b/q", "+@@ -1 +1 @@", "+c"]),
        "new.txt": ("renamed", []), "gone": ("deleted", ["-x"]), "link": ("modified", ["-t", "+/etc/passwd"]), "bin": ("modified", []),
        'ta\tb "q"': ("added", ["+tracked"]), "é.txt": ("added", ["+new"]), "secret": ("added", [])}, got


def test_a_review_goes_to_claude_and_back():
    base = review.read(REPO)["base"]
    review.comment(REPO, base, "why this?", file="sp ace.py", start=2, end=3, code=["-- x", "diff --git a/q b/q"])
    review.comment(REPO, base, "add a test")
    [mine, whole] = review.read(REPO, base)["threads"]
    review.edit(REPO, whole["review"], whole["id"], "add two tests")
    asked = review.prompt(REPO, base)
    assert "why this?" in asked and "diff --git a/q b/q" in asked and "add two tests" in asked and "add a test" not in asked
    assert review.prompt(REPO, base) is None  # once is enough

    # Claude answers with the command the message gave it, and commits, which leaves the review where it was.
    path = review.session(str(REPO), base)
    review.run("tuicr", "review", "add", "--session", path, "--target-file", "sp ace.py", "--line", 2, "--end-line", 3,
               "--username", "agent: Opus", "It's a header.")
    git("add", "-A"); git("commit", "-qm", "second")
    again = review.read(REPO)
    assert again["base"] == base and again["commits"][0]["notes"] == 3
    assert [(n["who"], n["text"]) for n in again["threads"][0]["notes"]] == [(None, "why this?"), ("Opus", "It's a header.")]

    # A reply goes with what came before it, a deleted comment leaves its thread to the reply, and a resolved one isn't sent.
    review.reply(REPO, mine["review"], mine["id"], "rename it")
    assert review.read(REPO, base)["unsent"] == 1
    asked = review.prompt(REPO, base)
    assert "rename it" in asked and "It's a header." in asked and "add two tests" not in asked
    review.delete(REPO, mine["review"], mine["id"])
    left = next(t for t in review.read(REPO, base)["threads"] if t["notes"][-1]["text"] == "rename it")
    assert left["code"] == ["-- x", "diff --git a/q b/q"]
    review.edit(REPO, left["review"], left["id"], "rename it, please"); review.resolve(REPO, left["review"], left["id"], True)
    assert review.read(REPO, base)["unsent"] == 0 and review.prompt(REPO, base) is None


def test_a_reviewed_file_comes_back_when_it_changes():
    base = review.read(REPO)["base"]
    review.reviewed(REPO, base, "é.txt", files(base)["é.txt"]["hash"], True)
    assert files(base)["é.txt"]["reviewed"]
    (REPO / "é.txt").write_text("newer\n")
    assert not files(base)["é.txt"]["reviewed"]


def said(cwd, base="", to=""):
    return {t["notes"][0]["text"]: (t["start"], t["loose"]) for t in review.read(cwd, base, to)["threads"]}


def test_a_commit_can_be_picked():
    git("add", "-A"); git("commit", "-qm", "third"); git("checkout", "-qb", "topic")
    for name in ("one", "two"):
        (REPO / f"{name}.py").write_text(f"def {name}():\n    return '{name}'\n"); git("add", "-A"); git("commit", "-qm", name)
    (REPO / "one.py").write_text("import os\n\ndef one():\n    return 'one'\n")
    d = review.read(REPO)
    now, two, one, third = d["commits"][:4]
    assert (now["sha"], two["name"], one["name"]) == ("", "two", "one") and d["trunk"]["base"] == third["sha"] and d["trunk"]["name"] == "main"
    assert set(files()) == {"one.py"}
    alone = review.read(REPO, one["parent"], one["sha"])
    assert [(f["path"], f["added"]) for f in alone["files"]] == [("one.py", 2)]  # as it was in that commit
    assert [f["path"] for f in review.read(REPO, one["parent"], two["sha"])["files"]] == ["one.py", "two.py"]

    # A comment on a commit is in the branch's review, where `:Review main` has it, and shows wherever that code does.
    review.comment(REPO, one["parent"], "say why", to=one["sha"], file="one.py", start=2, end=2, code=["    return 'one'"])
    kept = json.loads(review.session(str(REPO), third["sha"]).read_text())["files"]["one.py"]["line_comments"]["2"][0]
    assert kept["commit_id"] == one["sha"]
    assert said(REPO, one["parent"], one["sha"]) == {"say why": (2, False)} and "say why" not in said(REPO, two["parent"], two["sha"])
    assert said(REPO, third["sha"])["say why"] == (2, True)
    assert [c["notes"] for c in review.read(REPO)["commits"][:3]] == [0, 0, 1]
    assert "say why" in review.prompt(REPO, now["parent"])  # sent from any view

    # Git can't say what an amended commit became, so its comment is kept with the branch, marked with where it was made.
    git("checkout", "-q", "--", "one.py"); git("reset", "-q", "--hard", one["sha"]); git("commit", "-q", "--amend", "-m", "one, amended")
    d = review.read(REPO, third["sha"])
    assert d["trunk"]["notes"] == 1 and [t["commit"] for t in d["threads"] if t["notes"][0]["text"] == "say why"] == [one["sha"][:7]]

    # The tick is on what the file changes, so it's there in that commit and not in the others.
    review.reviewed(REPO, one["parent"], "one.py", alone["files"][0]["hash"], True, to=one["sha"])
    assert review.read(REPO, one["parent"], one["sha"])["files"][0]["reviewed"] and not review.read(REPO, one["parent"], two["sha"])["files"][1]["reviewed"]


def test_approval_follows_only_the_reviewed_commit():
    (REPO / "demo.mp4").write_bytes(b"demo")
    git("add", "demo.mp4"); git("commit", "-qm", "clip")
    base = review.trunk(str(REPO))["base"]
    d = review.read(REPO, base)
    assert review.clip(REPO, base, "demo.mp4") == ("video/mp4", b"demo")
    review.approve(REPO, base, "", d["version"], True)
    assert review.read(REPO, base)["approved"]
    (REPO / "demo.mp4").write_bytes(b"edited")
    assert not review.read(REPO, base)["approved"]
    git("add", "demo.mp4"); git("commit", "-qm", "new clip")
    assert not review.read(REPO, base)["approved"]
    try:
        review.approve(REPO, base, "", d["version"], True)
    except RuntimeError:
        pass
    else:
        raise AssertionError("An old approval covered a newer commit")
    (REPO / "outside.mp4").symlink_to(REPO.parent / "secret.mp4")
    (REPO.parent / "secret.mp4").write_bytes(b"private")
    try:
        review.clip(REPO, base, "outside.mp4")
    except RuntimeError:
        pass
    else:
        raise AssertionError("A clip escaped its checkout")
    (REPO / "outside.mp4").unlink()


def test_jj():
    """In a jj repository, and in a workspace of it that has no .git: the open change, picked changes, and a review that
    follows its change when that's rewritten."""
    home, lane = REPO.parent / "jj/main", REPO.parent / "jj/lane"
    home.mkdir(parents=True)
    jj = lambda at, *args: review.run("jj", "-R", at, "--quiet", *args)
    review.run("jj", "--quiet", "git", "init", "--no-colocate", home)
    (home / "a.py").write_text("a = 1\n"); jj(home, "commit", "-m", "first"); jj(home, "bookmark", "create", "main", "-r", "@-")
    jj(home, "workspace", "add", "-r", "main", lane)
    (lane / "b.py").write_text("b = 'second'\n"); jj(lane, "commit", "-m", "second")
    (lane / "a.py").write_text("a = 2\n"); (lane / "c.py").write_text("c = 'open'\n")
    ops = lambda: review.jj(str(lane), "op", "log", "--no-graph", "-T", "id")
    before, d = ops(), review.read(lane / ".")
    assert ops() == before  # looking leaves nothing in the repository's history
    assert [c["name"] for c in d["commits"]] == ["Working copy", "second", "first"] and d["trunk"]["name"] == "main"
    assert [f["path"] for f in d["files"]] == ["a.py", "c.py"]
    now, second, first = d["commits"]
    assert second["id"] == review.jj(str(lane), "log", "--no-graph", "-r", "@-", "-T", "change_id.short(8)")
    assert [f["path"] for f in review.read(lane, second["parent"], second["sha"])["files"]] == ["b.py"]
    assert [f["path"] for f in review.read(lane, d["trunk"]["base"])["files"]] == ["a.py", "b.py", "c.py"]
    review.comment(lane, second["parent"], "why b?", to=second["sha"], file="b.py", start=1, end=1, code=["b = 'second'"])
    review.comment(lane, now["parent"], "why c?", file="c.py", start=1, end=1, code=["c = 'open'"])

    # Rewritten from elsewhere, the files here are still the old commit's until this workspace is updated.
    jj(lane, "status")  # any jj command there records its edits
    jj(home, "describe", second["sha"], "-m", "second, reworded")
    assert [f["path"] for f in review.read(lane)["files"]] == ["a.py", "c.py"]
    jj(lane, "workspace", "update-stale")
    d = review.read(lane, second["parent"], second["sha"])
    assert d["to"] != second["sha"] and d["to"] == d["commits"][1]["sha"] and d["commits"][1]["name"] == "second, reworded"
    assert said(lane, second["parent"], second["sha"]) == {"why b?": (1, False), "why c?": (1, True)} and said(lane) == {"why c?": (1, False)}
    asked = review.prompt(lane, d["base"])
    assert "why b?" in asked and "why c?" in asked and review.read(lane)["unsent"] == 0


def test_an_edit_in_the_chat_has_its_lines():
    """The transcript has an edit when Claude asks for it, and what it changed only once it's been made."""
    server.CLAUDE_HOME = Path(tmp.name) / "claude"
    log = server.transcript_path(str(REPO), "s"); log.parent.mkdir(parents=True)
    def says(role, content, **more):
        with log.open("a") as f:
            f.write(json.dumps({"type": role, "message": {"content": content}, **more}) + "\n")
        return [server.without_patch(m) for m in server.chat_messages(str(REPO), "s")]
    use = lambda id, name, **i: says("assistant", [{"type": "tool_use", "id": id, "name": name, "input": {"file_path": "/x/a.py", **i}}])
    done = lambda id, result: says("user", [{"type": "tool_result", "tool_use_id": id, "content": ""}], toolUseResult=result)
    assert use("e1", "Edit", old_string="a", new_string="b") == [{"role": "tool", "text": "Edit · a.py"}]
    patch = [{"oldStart": 7, "oldLines": 2, "newStart": 7, "newLines": 2, "lines": [" x", "-a", "+b", "\\ No newline at end of file"]}]
    assert done("e1", {"structuredPatch": patch})[0]["edit"] == {"id": "e1", "file": "/x/a.py", "added": 1, "removed": 1}
    use("e2", "Write", content="1\n2\n"); use("e3", "Edit", old_string="a", new_string="b")
    done("e2", {"type": "create", "structuredPatch": []})
    assert "edit" not in done("e3", "Error: the file has changed")[2]
    assert [m["edit"]["hunks"] for m in server.chat_messages(str(REPO), "s")[:2]] == [
        [{"old": 7, "new": 7, "at": "", "lines": [" x", "-a", "+b"]}], [{"old": 0, "new": 1, "at": "", "lines": ["+1", "+2"]}]]


def test_a_long_chat_shows_its_end_while_the_rest_is_read():
    server.CLAUDE_HOME, server.AT_ONCE = Path(tmp.name) / "long", 2000
    log = server.transcript_path("/p", "s"); log.parent.mkdir(parents=True)
    log.write_text("".join(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": f"line {i}"}]}}) + "\n" for i in range(5000)))
    said = lambda: [m["text"] for m in server.chat_messages("/p", "s")]
    first = said()
    assert first[-1] == "line 4999" and 0 < len(first) < 50
    end = time.time() + 10
    while len(now := said()) < 5000:
        assert time.time() < end and now[-1] == "line 4999"
        time.sleep(0.01)
    assert now[0] == "line 0"


def test_the_plugin_finds_the_same_review():
    """tuicr-review.nvim names the file itself; if it stops agreeing, phone and nvim quietly keep two reviews."""
    lua = f"package.path=vim.fn.expand('~/Projects/tuicr-review.nvim/lua/?.lua;')..package.path; io.write(require('tuicr_review.session').path('{REPO}','{'a' * 40}'))"
    r = subprocess.run(["nvim", "--headless", "-u", "NONE", "-c", "lua " + lua, "-c", "q"], capture_output=True, text=True)
    assert r.stdout == str(review.session(str(REPO), "a" * 40)), (r.stdout, r.stderr)


if __name__ == "__main__":
    test_every_kind_of_change_shows()
    test_a_review_goes_to_claude_and_back()
    test_a_reviewed_file_comes_back_when_it_changes()
    test_a_commit_can_be_picked()
    test_approval_follows_only_the_reviewed_commit()
    test_jj()
    test_an_edit_in_the_chat_has_its_lines()
    test_a_long_chat_shows_its_end_while_the_rest_is_read()
    if (Path.home() / "Projects/tuicr-review.nvim").is_dir():
        test_the_plugin_finds_the_same_review()
    else:
        print("skipped the nvim plugin: it isn't in ~/Projects/tuicr-review.nvim")
    print("ok")
