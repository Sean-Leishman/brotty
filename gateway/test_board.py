"""A card follows its session from Queued to Review, a hand-edited board file survives brotty, and
threads nest as project → orchestrator → lanes with what needs you on top. A question is only offered
as a tap when all of it was on Claude's screen. In tmux a number
answers the question you were shown, and no other. brotty also starts on a server that has none of its add-ons.

Run: python3 gateway/test_board.py
"""
import json, shutil, subprocess, sys, tempfile, time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
import board, server


def test_card_follows_its_session_and_hand_edits_survive():
    with tempfile.TemporaryDirectory() as tmp:
        board.BOARD = Path(tmp) / "Agent Board.md"
        # typed by hand: a card with no id, and a note brotty doesn't understand
        board.BOARD.write_text(board.HEADER + "## Queued\n\n- [ ] **shopdb** — fix the `varlen` bugs\nremember: small PRs\n")
        [typed] = board.cards()
        assert (typed["project"], typed["task"], typed["column"]) == ("shopdb", "fix the `varlen` bugs", "Queued")
        assert typed["id"] in board.BOARD.read_text() and "remember: small PRs" in board.BOARD.read_text()

        lane = board.LANES / "ShopDB/fix-varlen"
        board.move(typed["id"], "Running", lane="ShopDB/fix-varlen", started=int(time.time()))
        pane = lambda state, n="41": [{"sock": "default", "n": n, "path": str(lane / "src"), "chat": "a", "state": state},
                                      {"sock": "default", "n": "7", "path": f"{lane}-2", "chat": "b", "state": "needs you"}]
        board.sync(pane("idle"))  # still starting: Claude hasn't picked the task up yet
        assert board.cards()[0]["column"] == "Running"

        board.move(typed["id"], "Running", started=int(time.time()) - board.START_GRACE_S - 1)
        for state, column in [("needs you", "Needs you"), ("working", "Running"), ("idle", "Review"),
                              ("idle", "Review"), ("working", "Running")]:  # replying in the session reopens it
            board.sync(pane(state))
            assert board.cards()[0]["column"] == column, (state, board.cards()[0]["column"])
        board.sync([])  # the session has ended
        assert board.cards()[0]["column"] == "Review"
        board.sync(pane("working", n="3"))  # reopened after a restart, which numbers panes afresh
        assert board.cards()[0]["column"] == "Running"

        board.BOARD.write_text(board.BOARD.read_text().replace("- [ ] **shopdb**", "- [x] **shopdb**"))  # ticked by hand
        assert board.cards()[0]["column"] == "Done"
        text = board.BOARD.read_text()
        assert "- [x] **shopdb** — fix the `varlen` bugs" in text and "remember: small PRs" in text


def test_an_orchestrators_card_waits_for_its_check():
    with tempfile.TemporaryDirectory() as tmp:
        board.BOARD = Path(tmp) / "Agent Board.md"
        card = board.add("game", "T3: rename player → character", by="meta anim")
        board.move(card["id"], "Running", chat="c1", started=1)
        for state, column in [("needs you", "Needs you"), ("idle", "Running")]:  # done, but not checked yet
            board.sync([{"n": "1", "path": "/", "chat": "c1", "state": state}])
            assert board.cards()[0]["column"] == column, (state, board.cards()[0]["column"])
        board.move(card["id"], "Review")
        board.note(card["id"], "passes; keep the old name as an alias?")
        board.sync([{"n": "1", "path": "/", "chat": "c1", "state": "idle"}])
        [c] = board.cards()
        assert (c["column"], c["by"], c["task"]) == ("Review", "meta anim", "T3: rename player → character")
        assert c["note"] == "passes; keep the old name as an alias?"


def test_threads_nest_under_their_orchestrator_and_say_what_needs_you():
    projects = [{"name": "Shop", "dir": "/p/shop", "session": "shop"}, {"name": "Audit", "dir": "/notes/Audit", "session": "Audit"}]
    pane = lambda n, path, where="shop:0", meta="", state="idle", done=False, title="t", by="": {
        "sock": "default", "n": n, "path": str(path), "where": where, "chat": n, "meta": meta, "by": by, "state": state, "done": done, "title": title}
    lane = board.LANES / "shop"
    card = lambda id, column, by=None, lane=None: {"id": id, "column": column, "project": "Shop", "task": id, "by": by, "lane": lane, "chat": None, "started": 0}
    out = board.tree([
        pane("1", "/p/shop/src", done=True), pane("2", "/p/shop", meta="meta"), pane("3", "/p/shop", meta="meta-anim"),
        pane("4", lane / "anim-run", state="needs you"), pane("5", lane / "decay", done=True, title="meta: decay"), pane("6", lane / "mine", title="lane: mine"),
        pane("7", "/notes", where="Audit:0"), pane("8", "/elsewhere/notes", where="x:0")],
        projects, [card("c5", "Running", "meta", "shop/decay"), card("c6", "Review", None, "shop/mine"),
                   card("next", "Queued", "meta"), card("codex", "Needs you", "meta-anim"), card("old", "Done")])
    groups = {g["name"]: g for g in out["groups"]}
    assert list(groups) == ["Shop", "Audit", "notes"]  # a project whose folder isn't its own is known by its tmux session
    nest = {t["n"]: [k["n"] for k in t["kids"]] for t in groups["Shop"]["threads"]}
    assert nest == {"1": [], "2": ["5"], "3": ["4"], "6": []}, nest  # by card, by area, and one started by hand
    metas = {t["meta"]: t for t in groups["Shop"]["threads"]}
    assert {t["n"]: (t["role"], t["title"]) for boss in groups["Shop"]["threads"] for t in (boss, *boss["kids"])} == {
        "1": ("", "t"), "2": ("orchestrator", "t"), "5": ("lane", "decay"), "3": ("orchestrator-anim", "t"), "4": ("lane", "t"), "6": ("lane", "mine")}
    assert [c["id"] for c in metas["meta"]["cards"]] == ["next"] and [c["id"] for c in groups["Shop"]["cards"]] == ["old"]
    # a lane that finished is its orchestrator's to check, so "5" isn't here
    assert [(x["kind"], x.get("n"), x["card"]) for x in out["needs"]] == [
        ("question", "4", None), ("question", None, "codex"), ("review", "6", "c6"), ("finished", "1", None)], out["needs"]

    [solo] = board.tree([pane("2", "/p/shop", meta="meta"), pane("5", lane / "decay")], projects, [])["groups"]
    assert [k["n"] for k in solo["threads"][0]["kids"]] == ["5"]  # no card, one orchestrator: its lane
    [far] = board.tree([pane("2", "/p/shop", meta="meta"), pane("9", board.LANES / "film/cut", by="meta /p/shop")], projects, [])["groups"]
    assert far["name"] == "Shop" and [k["n"] for k in far["threads"][0]["kids"]] == ["9"]  # started from another project

    # A hand-written card for a remote lane has no local checkout. The previous agent is still open.
    remote = lambda n, state: {**pane(n, board.LANES / "film/cut", by="meta /p/shop", state=state), "sock": "default@box", "machine": "box"}
    task = {**card("brief", "Needs you", "meta"), "task": "cut: trim the film"}
    for state in ("needs you", "idle"):
        out = board.tree([pane("2", "/p/shop", meta="meta"), remote("9", "idle"), remote("10", state)], projects, [task])
        assert out["needs"] == ([{"kind": "question", "group": "Shop", "sock": "default@box", "n": "10", "card": "brief"}]
                                if state == "needs you" else [])


def test_a_question_partly_off_the_screen_says_so():
    rule, panel = "─" * 60, lambda lines: "\n".join(f"{l:<62}│ side panel" for l in lines)
    ask = [" Do you want to proceed?", " ❯ 1. Yes", "   2. No", " esc to cancel"]
    whole = server.screen_menu("\n".join([rule, " Bash command", "   ls", *ask]))
    assert whole["whole"] and whole["text"] == "Bash command\nls\nDo you want to proceed?"
    # a long command: its top has scrolled off, and the side panel's border runs down the right
    cut = server.screen_menu(panel([" │ rm -r frames", "╌" * 60, " │ agent-guard: recursive delete", *ask]))
    assert not cut["whole"] and cut["text"] == "agent-guard: recursive delete\nDo you want to proceed?"
    # unless it's the one call in the transcript that ends like that and has no answer yet
    with tempfile.TemporaryDirectory() as tmp:
        server.CLAUDE_HOME = Path(tmp)
        t = server.transcript_path("/p", "s"); t.parent.mkdir(parents=True)
        call = lambda id, command: json.dumps({"message": {"content": [{"type": "tool_use", "id": id, "name": "Bash", "input": {"command": command}}]}})
        done = lambda id: json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": id, "content": "ok"}]}})
        def asked(*lines):
            t.write_text("\n".join(lines))
            q = server.full_menu("\n".join([" │ long enough to", " │  wrap", "╌" * 60, *ask]), lambda: ("/p", "s"))
            return q["whole"] and q["text"]
        long = "rm -r ~/x\necho long enough to wrap"
        assert asked(call("a", long)) == f"Bash command\n{long}\n\nDo you want to proceed?"
        assert not asked(call("a", long), done("a")) and not asked(call("a", long + " it")) and not asked()
        assert not asked(call("a", long), call("b", "ls; " + long))
    # a rule inside the command isn't the question's edge
    assert not server.screen_menu("\n".join(["   cat <<X", "   " + rule, "   X", *ask]))["whole"]


def test_an_answer_fits_the_same_question_in_a_narrower_window_and_no_other():
    def ask(command, *more, last="Yes, and switch to auto mode · auto mode handles these"):
        return server.screen_menu("\n".join(["─" * 60, " Bash command", "╌" * 60, *command, "╌" * 60, " Do you want to proceed?", " ❯ 1. Yes", f"   2. {last}", *more, " esc to cancel"]))
    wide = ask([" │ rm -r frames && echo done"])
    assert wide["text"] == "Bash command\nrm -r frames && echo done\nDo you want to proceed?"
    assert server.same_question(wide, ask([" │ rm -r frames &&", " │  echo done"], "      handles these", last="Yes, and switch to auto mode · auto mode"))
    assert not server.same_question(wide, ask([" │ rm -r frames/2 && echo done"])) and not server.same_question(wide, ask([" │ rm -r frames && echo done"], "   3. No"))
    assert not server.same_question(None, wide)


def test_only_claudes_answers_are_buttons_and_not_other_numbered_lines():
    """Screens of Claude Code 2.1.358."""
    rule, read = "─" * 60, lambda *lines: (m := server.screen_menu("\n".join(lines))) and (m["text"], [(o["n"], o["label"]) for o in m["options"]], m["whole"])
    ask = [" Do you want to proceed?", " ❯ 1. Yes", "   2. No", " esc to cancel"]
    said = ["❯ 1. merge it", "  2. push it", "● 1. I merge it.", "  2. I push it.", "  ⎿  $ cat > notes <<X", "     1. merge", "     X"]
    assert read(*said, rule, " Bash command", *ask) == ("Bash command\nDo you want to proceed?", [("1", "Yes"), ("2", "No")], True)
    assert not read(*said, rule, "❯\xa01. a draft", rule, "  ⏸ manual mode on")
    plan = ["▔" * 60, "   Here is Claude's plan:", "  " + "╌" * 56, "   1. make a.txt", "   2. list it", "  " + "╌" * 56, "  " + rule[4:],
            "   Would you like to proceed?", "     1. Yes, and use auto mode", "   ❯ 2. Tell Claude what to change"]
    assert read(*plan) == ("Here is Claude's plan:\n1. make a.txt\n2. list it\nWould you like to proceed?", [("1", "Yes, and use auto mode"), ("2", "Tell Claude what to change")], True)
    for tick, submit in ("❯", " "), (" ", "❯"):
        assert read(rule, "  Ask · Pick", "  │ Which?", "  │ 1. is old", f"  {tick} 1. [ ] Merge", "           1. merges", "    2. [ ] Push", "           2. pushes",
                    f"  {submit}    Submit") == ("Ask · Pick\nWhich?\n1. is old", [("1", "Merge"), ("2", "Push")], True)


def test_a_question_whose_answers_have_no_numbers():
    lines = ["● Claude's last words", "─" * 60, " Trust this folder?", " /p", "", " ❯ No, exit", "   Yes, I trust this folder", "", " enter to confirm · esc to cancel", ""]
    menu = server.screen_menu("\n".join(lines))
    assert (menu["text"], [(o["n"], o["label"]) for o in menu["options"]]) == ("Trust this folder?\n/p", [("1", "No, exit"), ("2", "Yes, I trust this folder")])
    assert not server.screen_menu("\n".join([*lines, "─" * 60, "❯ ", "─" * 60, "  ? for shortcuts"]))  # Claude quoting one


def test_the_popup_answers_the_question_you_were_shown():
    menu = lambda text, whole: {"text": text, "whole": whole, "submit": None, "options": [{"n": "1", "label": "Yes", "checked": None, "other": False}]}
    lane = lambda n, m: {"sock": "default", "n": n, "title": "t" + n, "role": "", "state": "needs you", "question": None, "menu": m, "kids": []}
    waiting, sent, real = [lane("1", menu("rm x", True)), lane("2", menu("only the end", False))], [], (board.gateway, board.subprocess.run, board.termios.tcflush, board.time.sleep)
    presses = iter(["1\n0\tone", "1\n0\ttwo", None])  # yes to the first; the same key on one that isn't all there; esc
    def fzf(*a, **k):
        said = next(presses)
        return subprocess.CompletedProcess(a, said is None, said)
    def gateway(path, body=None):
        if body:
            sent.append((path, body))
        return {"groups": [{"name": "app", "threads": waiting}]}
    board.gateway, board.subprocess.run, board.termios.tcflush, board.time.sleep = gateway, fzf, lambda *a: None, lambda s: None
    try:
        board.ask()
    finally:
        board.gateway, board.subprocess.run, board.termios.tcflush, board.time.sleep = real
    assert sent == [("/sessions/default/1/send", {"text": "1", "enter": False, "menu": menu("rm x", True)})]


def test_a_server_with_none_of_the_rest():
    """Only tmux, git and Claude Code: brotty starts, and its projects are the repositories in the projects folder."""
    with tempfile.TemporaryDirectory() as tmp:
        home, tools = Path(tmp) / "home", Path(tmp) / "bin"
        (home / "code/app/.git").mkdir(parents=True); (home / "code/notes").mkdir(); (home / ".config/brotty").mkdir(parents=True); tools.mkdir()
        (home / ".config/brotty/config.toml").write_text('projects = "~/code"\n')
        for tool in ("git", "tmux", "ps"):
            (tools / tool).symlink_to(shutil.which(tool))
        python = lambda code: subprocess.run([sys.executable, "-B", "-c", "import json, board, server; print(json.dumps(" + code + "))"],
            cwd=Path(__file__).parent, env={"HOME": str(home), "PATH": str(tools)}, capture_output=True, text=True)
        run = lambda code: json.loads(python(code).stdout)
        assert run("[(p['name'], p['dir'], p['session']) for p in server.project_status()]") == [["app", str(home / "code/app"), "app"]]
        assert run("[server.DESKTOPS, server.config.LESSONS, server.SELF_IP]") == [False, None, ""]
        assert run("board.add('app', 'fix it')['task']") == "fix it" and run("[(c['project'], c['column']) for c in board.cards()]") == [["app", "Queued"]]
        (home / "list").write_text('#!/bin/sh\necho "[{\\"name\\": \\"$1\\", \\"next\\": [\\"ship\\"]}]"\n'); (home / "list").chmod(0o755)
        (home / ".config/brotty/config.toml").write_text('project_list = "~/list web"\nboard = "~/code/notes/Agents.md"\n')
        assert run("server.project_status()") == [{"name": "web", "next": ["ship"]}] and run("board.cards()") == []
        assert run("board.add('web', 'ship')['task']") == "ship" and "ship" in (home / "code/notes/Agents.md").read_text()
        (tools / "tailscale").symlink_to(shutil.which("false"))  # there, but not up
        assert "isn't up" in python("1").stderr
        (home / ".config/brotty/password").write_text("aa:bb")
        assert run("server.PAGE_URL") == "http://localhost:8765"
        with (home / ".config/brotty/config.toml").open("a") as f:
            f.write("port = 8877\n")
        assert run("server.PAGE_URL") == "http://localhost:8877"


if __name__ == "__main__":
    test_card_follows_its_session_and_hand_edits_survive()
    test_an_orchestrators_card_waits_for_its_check()
    test_threads_nest_under_their_orchestrator_and_say_what_needs_you()
    test_a_question_partly_off_the_screen_says_so()
    test_an_answer_fits_the_same_question_in_a_narrower_window_and_no_other()
    test_only_claudes_answers_are_buttons_and_not_other_numbered_lines()
    test_a_question_whose_answers_have_no_numbers()
    test_the_popup_answers_the_question_you_were_shown()
    test_a_server_with_none_of_the_rest()
    print("ok")
