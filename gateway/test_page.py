"""brotty end to end: the page in Safari's engine at an iPhone's size, the gateway, tmux, and Claude Code asking for things,
here and on another machine. Whether an answer arrived is told by what the command it allowed has done.

Run, after a build of web/:
  uv run --no-project --with playwright==1.66.1 python gateway/test_page.py          a stand-in for Claude (standin_claude.py)
  uv run --no-project --with playwright==1.66.1 python gateway/test_page.py --real   the real one, on this machine: a minute, a little of
                                                                                                 your plan, and a conversation in ~/.claude

The browser runs in a container (podman), since Playwright's WebKit is built for Ubuntu only. The first run fetches it, 2 GB.
"""
import importlib.metadata, json, os, re, shutil, signal, socket, subprocess, sys, tempfile, threading, time
from pathlib import Path

import playwright
from playwright.sync_api import expect, sync_playwright

HERE, REAL, YOURS = Path(__file__).resolve().parent, "--real" in sys.argv, dict(os.environ)
VERSION = importlib.metadata.version("playwright")
RUN = "Run exactly this with Bash and nothing else: "
tmp = tempfile.TemporaryDirectory()
T = Path(tmp.name)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def until(what, s=10):
    end = time.time() + s
    while not (got := what()):
        assert time.time() < end, "it never came"
        time.sleep(0.05)
    return got


def start_browser(stops):
    """Playwright's server, from this very package, so that it's the version the tests talk to."""
    port, driver = free_port(), Path(playwright.__file__).parent / "driver"
    name = f"brotty-test-{port}"
    stops.append(lambda: subprocess.run(["podman", "rm", "-f", "-t", "0", name], capture_output=True, env=YOURS))  # it doesn't mind being asked to stop
    p = subprocess.Popen(["podman", "run", "--rm", f"--name={name}", "--init", "--network=host", "--ipc=host", "--security-opt=label=disable", "-v", f"{driver}:/driver:ro",
                          f"mcr.microsoft.com/playwright:v{VERSION}-noble", "/driver/node", "/driver/package/cli.js", "run-server", f"--port={port}", "--host=127.0.0.1"],
                         stdout=subprocess.PIPE, text=True)
    for line in p.stdout:  # it says so once it listens
        if "Listening" in line:
            return f"ws://127.0.0.1:{port}/"
    raise SystemExit("The browser didn't start. podman's reason is above.")


class Session:
    """Claude Code in a tmux of its own, whose home is `home`. `machine` is the name brotty knows its machine by, if it's another one."""
    def __init__(self, home, machine=None):
        self.work = home / "Projects/.worktrees/app/fix" if machine else home / "Projects/app"
        self.work.mkdir(parents=True)
        self.env = {**{k: v for k, v in os.environ.items() if k != "TMUX"}, "HOME": YOURS["HOME"] if REAL else str(home), "TMUX_TMPDIR": str(home)}
        claude = "claude --model haiku --permission-mode default" if REAL else f"bash -c 'exec -a claude {sys.executable} -B {HERE}/standin_claude.py'"
        self.tmux("-f", "/dev/null", "new-session", "-d", "-x", "100", "-y", "30", "-c", str(self.work), f"exec {claude}")
        self.key = f"default{'@' + machine if machine else ''}/" + self.tmux("list-panes", "-F", "#{pane_id}").strip()[1:]
        self.name = machine or "here"

    def tmux(self, *a):
        r = subprocess.run(["tmux", "-L", "default", *a], env=self.env, capture_output=True, text=True)
        assert not r.returncode, r.stderr
        return r.stdout

    def screen(self):
        return self.tmux("capture-pane", "-p")

    def asks(self, text):
        """Type it at the computer, and wait until Claude asks."""
        free = lambda x: re.search(r"^❯\s", x, re.M) and "esc to interrupt" not in x and "❯ 1. Yes" not in x  # the last question can stay a while
        until(lambda: free(self.screen()), 30)
        self.tmux("send-keys", "-l", text)
        time.sleep(0.3)
        self.tmux("send-keys", "Enter")
        until(lambda: "❯ 1. Yes" in self.screen(), 40)

    def made(self, name):
        return (self.work / name).exists()


def in_list(page, s):
    if page.locator(".pane .back").first.is_visible():
        page.locator(".pane button.back").tap()
    return page.locator(f'.ask.question[data-key="{s.key}"]')


def in_chat(page, s):
    if not page.locator(f'.pane[data-key="{s.key}"]').count():
        in_list(page, s)
        page.locator(f'#tree .row[data-key="{s.key}"] .to').tap()
    return page.locator(f'.pane[data-key="{s.key}"]')


def stop_the_list(page):
    """The page keeps what it shows. One request has to fail first: the one before it may still have been on its way."""
    with page.expect_event("requestfailed", lambda r: r.url.endswith("/threads")):
        page.route("**/threads", lambda r: r.abort())


def test_orange_themes_and_icon(page, s):
    for mode in "light", "dark":
        page.emulate_media(color_scheme=mode)
        page.reload()
        expect(page.locator("html")).to_have_attribute("data-scheme", "orange-" + mode)
    icon = page.request.get(page.locator('link[rel="icon"]').evaluate("(icon) => icon.href"))
    assert icon.ok and icon.headers["content-type"] == "image/png"
    page.get_by_role("button", name="Settings", exact=True).tap()
    page.get_by_role("button", name="Orange Light", exact=True).tap()
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-scheme", "orange-light")


def test_a_folder_is_trusted(page, s, where):
    """Its answers have no numbers, and the question has a link in it."""
    where(page, s).get_by_role("button", name="Yes, I trust this folder").tap()
    until(lambda: "Trust this folder?" not in s.screen() and re.search(r"^❯\s", s.screen(), re.M))
    expect(in_list(page, s)).to_have_count(0)


def test_yes_and_no(page, s, where):
    for name, button in ("yes", "Yes"), ("no", "No"):
        name = f"{where.__name__}-{name}"
        s.asks(f"{RUN}touch {name}")
        ask = where(page, s)
        expect(ask).to_contain_text(f"touch {name}")
        ask.get_by_role("button", name=button, exact=True).tap()
        expect(ask.get_by_role("button", name=button, exact=True)).to_have_count(0)  # it goes from the page by itself
        if button == "Yes":
            until(lambda: s.made(name))
        else:
            until(lambda: "❯ 1. Yes" not in s.screen())
            assert not s.made(name)


def test_the_window_got_narrower_since_you_were_shown_the_question(page, s):
    """As it does when a phone looks at it. The page is kept from noticing, so that what you tap is what was asked before."""
    s.asks(f"{RUN}touch narrow # and some more words, so that the question wraps in a narrower window than this one")
    ask = in_list(page, s)
    expect(ask).to_contain_text("touch narrow")
    stop_the_list(page)
    s.tmux("resize-window", "-x", "48")
    until(lambda: max(map(len, s.screen().splitlines())) <= 48 and "❯ 1. Yes" in s.screen())
    ask.get_by_role("button", name="Yes", exact=True).tap()
    until(lambda: s.made("narrow"))
    page.unroute("**/threads")
    s.tmux("resize-window", "-x", "100")


def test_an_answer_never_goes_to_another_question(page, s):
    s.asks(f"{RUN}touch first")
    ask = in_list(page, s)
    expect(ask).to_contain_text("touch first")
    stop_the_list(page)
    s.tmux("send-keys", "Escape")  # answered at the computer, and Claude is on to something else
    s.asks(f"{RUN}touch second")
    ask.get_by_role("button", name="Yes", exact=True).tap()
    expect(page.locator("#toast")).to_contain_text("gone or changed")
    page.unroute("**/threads")
    expect(ask).to_contain_text("touch second")
    assert "❯ 1. Yes" in s.screen() and not s.made("first") and not s.made("second")
    ask.get_by_role("button", name="Yes", exact=True).tap()
    until(lambda: s.made("second"))


def test_a_command_taller_than_the_screen_is_shown_whole(page, s):
    s.tmux("resize-window", "-y", "16")
    s.asks(f"{RUN}touch tall # it starts here{' and goes on' * 90} to the end")
    assert "it starts here" not in s.screen().split("Bash command")[-1].split("Do you want")[0]
    ask = in_list(page, s)
    expect(ask).to_contain_text("it starts here")
    ask.get_by_role("button", name="Yes", exact=True).tap()
    until(lambda: s.made("tall"))
    s.tmux("resize-window", "-y", "30")


def test_a_message_gets_there_and_so_does_the_reply(page, s):
    pane = in_chat(page, s)
    until(lambda: re.search(r"^❯\s", s.screen(), re.M) and "esc to interrupt" not in s.screen(), 30)
    pane.locator("#ttext").fill("Say only the word pineapple")
    pane.locator("#tsend").tap()
    expect(pane.locator(".msg.you").last).to_contain_text("pineapple")
    expect(pane.locator(".msg.md").last).to_contain_text("pineapple", ignore_case=True, timeout=30_000)


def test_letters_left_in_claudes_box_arent_sent_with_your_message(page, s):
    pane = in_chat(page, s)
    until(lambda: re.search(r"^❯\s", s.screen(), re.M) and "esc to interrupt" not in s.screen(), 30)
    s.tmux("send-keys", "-l", "fhjj")
    s.tmux("send-keys", "C-j")  # and an empty line, which takes Clear more than one ctrl+u
    expect(pane.locator(".draft")).to_contain_text("not sent")
    pane.locator("#ttext").fill("Say only the word lemon")
    pane.locator("#tsend").tap()
    expect(pane.locator(".msg.you").last).to_have_text("Say only the word lemon", timeout=30_000)
    pane.locator(".draft").get_by_role("button", name="Clear").tap()
    expect(pane.locator(".draft")).to_have_count(0)
    assert "fhjj" not in s.screen()


def test_a_message_stuck_in_claudes_box_is_shown_as_not_sent(page, s):
    pane, text = in_chat(page, s), "Say only the word cherry"
    page.route("**/send", lambda r: (s.tmux("send-keys", "-l", text), r.fulfill(json={})))  # its Enter didn't count
    pane.locator("#ttext").fill(text)
    pane.locator("#tsend").tap()
    expect(pane.locator(".draft")).to_contain_text("not sent")
    expect(pane.locator(".pending")).to_have_count(0)
    page.unroute("**/send")
    pane.locator(".draft").get_by_role("button", name="Send").tap()
    expect(pane.locator(".msg.you").last).to_have_text(text, timeout=30_000)
    expect(pane.locator(".draft")).to_have_count(0)


def test_messages_sent_while_claude_works_are_queued_and_then_said(page, s):
    pane = in_chat(page, s)
    until(lambda: re.search(r"^❯\s", s.screen(), re.M) and "esc to interrupt" not in s.screen(), 30)
    def send(text):
        pane.locator("#ttext").fill(text)
        pane.locator("#tsend").tap()
    send("Write the numbers from 1 to 300 in words, one per line, without tools")
    until(lambda: "esc to interrupt" in s.screen())
    fruit = [f"Then say only the word {w}" for w in ("mango", "papaya")]
    for text in fruit:
        send(text)
    waiting = fruit[1:] if REAL else fruit  # the real one takes in at once what comes before it has begun to answer
    how = "Queued|Sending|Sent" if REAL else "Queued"  # and once in 2,000 times it doesn't record what it queued
    expect(pane.locator(".pending")).to_have_text([re.compile(f"{text}({how})$") for text in waiting])
    expect(pane.locator(".pending")).to_have_count(0, timeout=60_000)
    until(lambda: [t for t in pane.locator(".msg.you").all_inner_texts() if t in fruit] == fruit)  # a moment after it left the queue


def test_a_chat_that_stays_the_same_isnt_sent_again(page, s):
    in_chat(page, s)
    page.wait_for_timeout(1500)
    for _ in range(2):
        with page.expect_response(lambda r: "/chat" in r.url) as reply:
            pass
        assert len(reply.value.body()) < 1000


def test_the_slash_commands_come_and_fit_the_screen(page, s):
    """Wider than it, Safari on iPhone would enlarge their text too. This WebKit doesn't, so only the width is checked."""
    skill = s.work / ".claude/skills/wordy/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(f"---\ndescription: {'It goes on and on. ' * 7}\n---\n")
    pane = in_chat(page, s)
    page.route("**/commands?*", lambda r: r.abort(), times=1)
    with page.expect_event("requestfailed", lambda r: "/commands?" in r.url):
        page.reload()  # it opens the session again by itself, and asks for them again when you type "/"
    pane.locator("#ttext").fill("/wordy")
    row = pane.get_by_role("option", name="/wordy")
    expect(row).to_contain_text("It goes on")
    assert row.bounding_box()["width"] < page.viewport_size["width"]
    pane.locator("#ttext").fill("")


def test_a_failed_review_opens_even_without_a_local_project(page, s):
    import board
    in_list(page, s)
    card = board.add("Imported", "Check delivery")
    board.move(card["id"], "Review", note="Tests failed")
    failures = page.locator(".inbox-group").filter(has_text="Failures")
    failures.locator("summary").tap()
    expect(failures).to_contain_text("Tests failed")
    page.locator(".dashboard summary").tap()
    group = page.locator(".dashboard section").filter(has_text="Imported")
    expect(group.get_by_role("button", name=re.compile("^Start"))).to_have_count(0)
    group.locator(".to").tap()
    expect(page.locator(".pane.project .card")).to_contain_text("Check delivery")
    in_list(page, s)
    board.remove(card["id"])


def test_remote_codex_behind_node_can_be_answered(page, s):
    in_list(page, s)
    shutil.copy("/bin/bash", s.work / "codex")
    (s.work / "prompt").write_text("""echo '• Working (3h 07m 55s • esc to interrupt)'
while [ ! -f ask ]; do sleep 0.1; done
clear
echo '  Folder access
  Trust this folder?
› 1. Trust and continue
  2. Back to Agent Command Center
  enter continue · esc back'
read -r answer && touch accepted
""")
    (s.work / "codex.js").write_text("""
require('child_process').spawnSync('./codex', ['prompt'], {stdio: 'inherit'});
setTimeout(() => {}, 30000);
""")
    pane = s.tmux("new-window", "-dP", "-F", "#{pane_id}", "-c", str(s.work), "node", "codex.js").strip()
    key = f"default@{s.name}/{pane[1:]}"
    expect(page.locator(f'#tree .row[data-key="{key}"] .state.working')).to_contain_text("3h 7m")
    (s.work / "ask").touch()
    row = page.locator(f'.ask.question[data-key="{key}"]')
    row.get_by_role("button", name="Trust and continue").tap()
    until(lambda: s.made("accepted"))
    # The wrapper still has the old question on its screen, but no Codex to answer.
    expect(page.locator(f'#tree .row[data-key="{key}"]')).to_have_count(0)
    s.tmux("kill-pane", "-t", pane)


def test_codex_opens_on_its_live_screen(page, s):
    root = T / "home/.codex/sessions/2026/12/28"
    root.mkdir(parents=True)
    sid = "00000000-0000-4000-8000-000000000001"
    log = root / f"rollout-example-{sid}.jsonl"
    log.write_text(json.dumps({"type": "session_meta", "payload": {"id": sid, "cwd": str(s.work)}}) + "\n")
    script = T / "standin.py"
    script.write_text(r"""
import json, os, sys, tty
from datetime import datetime, timedelta, timezone
tty.setraw(0)
h = os.get_terminal_size().lines
with open(sys.argv[1], "a") as log:
    def event(at, **payload):
        print(json.dumps({"type": "event_msg", "timestamp": at.isoformat(), "payload": payload}), file=log, flush=True)
    def note(kind, text):
        item = {"type": kind, "content": [{"type": "text", "text": text}]}
        event(datetime.now(timezone.utc), type="item_completed", item=item)
    def choose(heading, options, footer, selected=0, first=1, arrows=""):
        while True:
            rows = [f"{'›' if i == selected else ' '}{f' {i + first}. ' if i + first <= 9 else '     '}{label}"
                    for i, label in enumerate(options)]
            hint = {"More reasoning…": "enter select · esc back", "Ultra": "enter apply · s session · esc back"}.get(options[selected], footer)
            screen = "\r\n".join([heading, arrows, *rows, hint])
            print(f"\033[2J\033[{h-len(rows)-3};1H{screen}", end="", flush=True)
            key = sys.stdin.buffer.read(1)
            if key in (b"\r", b"\n") or (key == b"s" and "s session" in footer):
                return options[selected]
            if key == b"\033":
                arrow = sys.stdin.buffer.read(2)
                selected = min(selected + 1, len(rows) - 1) if arrow == b"[B" else max(selected - 1, 0)
    working, model, effort = True, "GPT-6 Luna", "high"
    event(datetime.now(timezone.utc) - timedelta(minutes=3), type="task_started")
    note("UserMessage", "Check orders")
    note("AgentMessage", "Checking orders")
    while True:
        text = ""
        while True:
            box = text or "\033[2mAsk Codex to do anything\033[0m"
            status = " (esc to interrupt)" if working else ""
            prompt = "»" if effort == "ultra" else "›"
            print(f"\033[2J\033[{h-5};1HChecking orders{status}\r\n──────────────\r\n{prompt} {box}\r\n──────────────\r\n  {model} {effort} · project\r\n  ? for shortcuts\033[{h-3};3H", end="", flush=True)
            ch = sys.stdin.buffer.read(1).decode()
            if ch in "\r\n":
                break
            text += ch
        if text == "/model":
            model = choose("Select Model and Effort", ["GPT-6 Luna (current)", "GPT-5.6 Luna"],
                           "enter select · esc back", first=9, arrows="↑")
            level = choose(f"Select Reasoning Level for {model}", ["Low (default)", "High", "More reasoning…"],
                           "enter default · s session · esc back")
            if level == "More reasoning…":
                level = choose("Advanced Reasoning\r\n  ⚠ Consumes usage limits faster", ["Max", "Ultra"],
                               "enter default · s session · esc back")
            effort = level.split()[0].lower()
            continue
        pickers = {
            "/permissions": ("Update Model Permissions", ["Ask for approval (current)", "Read Only"]),
            "/review": ("Select a review preset", ["Review against a base branch", "Review uncommitted changes"]),
            "/new": ("Where should the new conversation run?", ["Use current Git worktree", "Create new Git worktree"]),
        }
        if text in pickers:
            heading, options = pickers[text]
            choice = choose(heading, options, "enter select · esc back")
            note("AgentMessage", "Selected " + choice)
            continue
        note("UserMessage", text)
        note("AgentMessage", "Received " + text)
        event(datetime.now(timezone.utc), type="task_complete", duration_ms=183000)
        working = False
""")
    (s.work / "orders.py").write_text("price = 19\n")
    pane = s.tmux("new-window", "-dP", "-F", "#{pane_id}", "-c", str(s.work),
                  f"exec bash -c 'exec -a codex {sys.executable} {script} {log}'").strip()
    s.tmux("select-pane", "-t", pane, "-T", "⠸ Check orders")
    in_list(page, s)
    row = page.locator('#tree .row').filter(has_text="Check orders")
    expect(row).to_contain_text("Codex")
    expect(row).to_contain_text("Working")
    expect(row).to_contain_text("Sent ")
    expect(row.locator(".state.working")).to_contain_text("3m ")
    expect(row).to_contain_text("GPT-6 Luna · high effort")
    row.locator(".to").tap()
    expect(page.locator(".tchat")).to_contain_text("Checking orders")
    expect(page.locator(".msg.you + time")).to_be_visible()
    expect(page.locator(".tchat .busy")).to_contain_text("3m ")
    page.locator("#ttext").fill("Check delivery")
    page.locator("#tsend").tap()
    expect(page.locator(".tchat")).to_contain_text("Received Check delivery")
    expect(page.locator(".tchat")).to_contain_text("Worked for 3m 3s")
    expect(page.locator(".tchat .busy")).to_have_count(0)
    page.get_by_role("button", name="Diff", exact=True).tap()
    expect(page.locator("div.diff")).to_contain_text("price = 19")
    page.get_by_role("button", name="Codex", exact=True).tap()
    expect(page.locator(".tscreen")).to_contain_text("Checking orders")
    url = f"{page.url.split('#')[0]}sessions/default/{pane[1:]}/send"
    assert page.request.post(url, headers={"X-Brotty": "1"}, data={"key": "Enter"}).status == 409
    assert page.request.post(url, headers={"X-Brotty": "1"}, data={"provider": "codex", "menu": {"text": "Old question"}, "text": "1"}).status == 409
    page.get_by_role("button", name="Chat", exact=True).tap()
    page.locator("#ttext").fill("/model")
    page.locator("#tsend").tap()
    menu = page.locator(".tmenu")
    expect(menu).to_contain_text("Select Model and Effort")
    menu.get_by_role("button", name="GPT-5.6 Luna", exact=True).tap()
    expect(menu).to_contain_text("Select Reasoning Level for GPT-5.6 Luna")
    menu.get_by_role("button", name="High", exact=True).tap()
    expect(menu).to_have_count(0)
    expect(page.locator(".pane .recap summary")).to_contain_text("GPT-5.6 Luna · high effort")
    page.locator("#ttext").fill("/model")
    page.locator("#tsend").tap()
    menu.get_by_role("button", name="Browse all models").tap()
    expect(page.locator(".tscreen")).to_contain_text("Select Model and Effort")
    page.get_by_role("button", name="Down", exact=True).tap()
    expect(page.locator(".tscreen")).to_contain_text("›     GPT-5.6 Luna")
    page.get_by_role("button", name="Enter", exact=True).tap()
    expect(page.locator(".tscreen")).to_contain_text("Select Reasoning Level")
    page.get_by_role("button", name="Use effort for this session").tap()
    expect(page.locator(".pane .recap summary")).to_contain_text("GPT-5.6 Luna · low effort")
    page.get_by_role("button", name="Chat", exact=True).tap()
    page.locator("#ttext").fill("/model")
    page.locator("#tsend").tap()
    menu.get_by_role("button", name="GPT-5.6 Luna", exact=True).tap()
    menu.get_by_role("button", name="More reasoning…", exact=True).tap()
    expect(menu).to_contain_text("Advanced Reasoning")
    menu.get_by_role("button", name="Ultra", exact=True).tap()
    expect(page.locator(".pane .recap summary")).to_contain_text("GPT-5.6 Luna · ultra effort")
    for command, choice in (("/permissions", "Read Only"), ("/review", "Review uncommitted changes"),
                            ("/new", "Create new Git worktree")):
        page.locator("#ttext").fill(command)
        page.locator("#tsend").tap()
        menu.get_by_role("button", name=choice, exact=True).tap()
        expect(page.locator(".tchat")).to_contain_text("Selected " + choice)

    s.tmux("select-pane", "-t", pane, "-T", "Check orders")
    in_list(page, s)
    s.tmux("set-option", "-p", "-t", pane, "@brotty_done", "1")
    inbox = page.get_by_role("region", name="Inbox")
    inbox.get_by_text("Finished", exact=False).tap()
    others = inbox.locator(".finished").filter(has_not_text="Check orders").get_by_role("button", name="Seen", exact=True)
    for _ in range(others.count()):
        others.first.tap()
    inbox.get_by_role("button", name=re.compile("Check orders")).tap()
    in_list(page, s)
    expect(inbox.get_by_role("heading", name="Inbox", exact=True)).to_be_visible()
    expect(inbox.get_by_text("Inbox is clear.")).to_be_visible()
    expect(inbox.locator("summary")).to_have_count(0)
    expect(page.locator("#need ~ details")).to_have_count(0)
    row.locator(".to").tap()
    if REAL:
        return
    tools = T / "bin"
    for name in ("claude", "codex"):
        binary = tools / name
        binary.write_text(f'#!/bin/sh\npwd > {T}/{name}.cwd\nprintf "%s\\n" "$@" > {T}/{name}.args\nsleep 60\n')
        binary.chmod(0o755)
    base = page.url.split("#")[0]
    key = f"sessions/default/{pane[1:]}"
    headers = {"X-Brotty": "1"}
    stale = page.request.post(base + key + "/switch", headers=headers, data={"target": "claude", "session": "wrong"})
    assert stale.status == 409 and not (T / "claude.args").exists()
    expect(page.locator(".recap.agents")).to_contain_text("Claude exhausted")
    page.locator(".pane .recap summary").tap()
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Continue in Claude").tap()
    until((T / "claude.args").exists)
    assert (T / "claude.cwd").read_text().strip() == str(s.work)
    [handoff] = (T / "home/.local/state/brotty/handoffs").glob("*.md")
    assert "Received Check delivery" in handoff.read_text() and handoff.stat().st_mode & 0o777 == 0o600
    assert "Checking orders" in s.tmux("capture-pane", "-pt", pane)
    s.tmux("kill-pane", "-t", pane)
    in_list(page, s)
    page.locator(".agents summary").tap()
    page.get_by_role("button", name="Restore", exact=True).tap()
    until((T / "codex.args").exists)
    assert (T / "codex.args").read_text().splitlines() == ["resume", sid]
    assert (T / "codex.cwd").read_text().strip() == str(s.work)


def test_mission_review_and_briefing(page, s):
    (T / "home/.codex/models_cache.json").write_text(json.dumps({"models": [
        {"visibility": "list", "slug": "test-light", "priority": 2, "supported_reasoning_levels": [{"effort": "high"}]},
        {"visibility": "list", "slug": "test-strong", "priority": 1, "supported_reasoning_levels": [{"effort": "high"}]}]}))
    (T / "bin/codex").write_text(f'#!/bin/sh\necho "$@" > {T}/review.flags\ncat > {T}/review.patch\necho "Check missing tax"\n')
    (T / "bin/claude").write_text(f'#!/bin/sh\necho "$@" > {T}/mission.args\nsleep 60\n')
    page.get_by_role("button", name="Threads", exact=True).tap()
    page.get_by_role("button", name="Briefing", exact=True).tap()
    expect(page.locator(".workflow")).to_contain_text("Since ")
    in_list(page, s)
    page.get_by_role("button", name="Review", exact=True).tap()
    selector = page.get_by_label("Session to review")
    expect(selector).to_be_visible()
    selector.select_option(index=next(i for i, name in enumerate(selector.locator("option").all_text_contents()) if "box ·" not in name))
    expect(page.locator("div.diff")).to_contain_text("price = 19")
    page.locator("div.diff summary").tap()
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Review with test-strong").tap()
    expect(page.locator("div.diff")).to_contain_text("Check missing tax")
    assert "--sandbox read-only --model test-strong --effort high" in (T / "review.flags").read_text()
    assert "price = 19" in (T / "review.patch").read_text()
    page.get_by_role("button", name="Comment on it all").tap()
    page.get_by_label("Comment", exact=True).fill("Please check this")
    page.once("dialog", lambda d: d.dismiss())
    page.get_by_role("button", name="Chat", exact=True).tap()
    expect(page.get_by_label("Comment", exact=True)).to_have_value("Please check this")
    in_list(page, s)
    page.get_by_role("button", name="Missions", exact=True).tap()
    page.get_by_label("Goal", exact=True).fill("Check the delivery workflow")
    page.get_by_role("combobox", name="Orchestrator").select_option("claude")
    page.get_by_role("combobox", name="Workers").select_option("codex")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Start mission").tap()
    until((T / "mission.args").exists)
    prompt = (T / "mission.args").read_text()
    assert "Check the delivery workflow" in prompt and "codex workers" in prompt
    until(lambda: re.search(r"meta-\w+ Check the delivery workflow", s.tmux("list-panes", "-a", "-F", "#{@meta} #{@brotty_goal}")))


def main(stops):
    home, far, tools = T / "home", T / "far", T / "bin"
    for d in home / ".config/brotty", far, tools:
        d.mkdir(parents=True)
    (home / ".config/brotty/config.toml").write_text("" if REAL else 'machines = ["me@box"]\n')
    (home / ".config/brotty/claude_usage.prom").write_text(
        'claude_code_rate_limit_used_percent{window="seven_day"} 100\n'
        'claude_code_rate_limit_resets_at_seconds{window="seven_day"} ' + str(int(time.time()) + 3600))
    address = start_browser(stops)
    # From here on this process is the gateway of someone whose home is `home`. brotty's modules read where things are when
    # they're imported, so none may be before this: one that was gave these tests your board and your other machines.
    os.environ.update(HOME=str(home), CODEX_HOME=str(home / ".codex"), TMUX_TMPDIR=str(home), FAR=str(far), PATH=f"{tools}:{os.environ['PATH']}")
    os.environ.pop("XDG_CONFIG_HOME", None)
    os.environ["XDG_CACHE_HOME"] = str(home / ".cache")
    assert not {"config", "board", "server"} & set(sys.modules)
    import server
    from test_machines import SSH  # an `ssh` that runs the command in $FAR, on this machine
    assert all(p.is_relative_to(T) for p in (server.config.FILE, server.board.BOARD, server.machines.HERE, server.TMUX_DIR, server.SETTINGS))
    (tools / "ssh").write_text(SSH)
    (tools / "ssh").chmod(0o755)
    sessions = []
    for where in [(home,)] if REAL else [(home,), (far, "box")]:
        sessions.append(s := Session(*where))
        stops.append(lambda s=s: s.tmux("kill-server"))
    project = str(sessions[0].work)
    subprocess.run(["git", "init", "-q", project], check=True)
    subprocess.run(["git", "-C", project, "-c", "user.email=test@example.org", "-c", "user.name=test", "commit", "-qm", "Initial", "--allow-empty"], check=True)
    server.TAILSCALE = True  # so that this machine's own requests are let in
    server.DESKTOPS = server.VOICE = False
    if REAL:
        server.CLAUDE_HOME = Path(YOURS["HOME"]) / ".claude"
    server.machines.start()
    stops.extend(lambda m=m: m.ssh and m.ssh.terminate() for m in server.machines.known.values())
    for loop in server.watch_sessions, server.restore_widths:
        threading.Thread(target=loop, daemon=True).start()
    gateway = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=gateway.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        page = p.webkit.connect(address).new_context(**p.devices["iPhone 13"]).new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(10_000)
        expect.set_options(timeout=10_000)
        page.goto(f"http://127.0.0.1:{gateway.server_port}/")

        def check(test, s, *more):
            began = time.time()
            try:
                test(page, s, *more)
            except BaseException:
                page.screenshot(path="/tmp/brotty-test-page.png")
                print(f"FAILED {test.__name__} ({s.name}). The page: /tmp/brotty-test-page.png. Claude's screen:\n{s.screen()}", flush=True)
                raise
            print(f"{time.time() - began:5.1f} s  {s.name:5} {test.__name__[5:].replace('_', ' ')}{', ' + more[0].__name__.replace('_', ' ') if more else ''}", flush=True)

        check(test_orange_themes_and_icon, sessions[0])
        for s, where in zip(sessions, (in_chat, in_list)):
            check(test_a_folder_is_trusted, s, where)
        for s in sessions:
            check(test_yes_and_no, s, in_list)
            check(test_yes_and_no, s, in_chat)
            for test in (test_the_window_got_narrower_since_you_were_shown_the_question, test_an_answer_never_goes_to_another_question,
                         test_a_command_taller_than_the_screen_is_shown_whole, test_a_message_gets_there_and_so_does_the_reply,
                         test_letters_left_in_claudes_box_arent_sent_with_your_message,
                         test_a_message_stuck_in_claudes_box_is_shown_as_not_sent, test_messages_sent_while_claude_works_are_queued_and_then_said, test_a_chat_that_stays_the_same_isnt_sent_again,
                         test_the_slash_commands_come_and_fit_the_screen):
                check(test, s)
        if not REAL:
            check(test_a_failed_review_opens_even_without_a_local_project, sessions[0])
            check(test_remote_codex_behind_node_can_be_answered, sessions[1])
        check(test_codex_opens_on_its_live_screen, sessions[0])
        if not REAL:
            check(test_mission_review_and_briefing, sessions[0])
        assert not errors, errors


if __name__ == "__main__":
    stops = []  # what to stop, however this ends
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))
    try:
        main(stops)
    finally:
        for stop in reversed(stops):
            stop()
    print("ok")
