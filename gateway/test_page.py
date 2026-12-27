"""brotty end to end: the page in Safari's engine at an iPhone's size, the gateway, tmux, and Claude Code asking for things,
here and on another machine. Whether an answer arrived is told by what the command it allowed has done.

Run, after a build of web/:
  uv run --no-project --with playwright==1.66.1 python gateway/test_page.py          a stand-in for Claude (standin_claude.py)
  uv run --no-project --with playwright==1.66.1 python gateway/test_page.py --real   the real one, on this machine: a minute, a little of
                                                                                                 your plan, and a conversation in ~/.claude

The browser runs in a container (podman), since Playwright's WebKit is built for Ubuntu only. The first run fetches it, 2 GB.
"""
import importlib.metadata, os, re, signal, socket, subprocess, sys, tempfile, threading, time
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


def main(stops):
    home, far, tools = T / "home", T / "far", T / "bin"
    for d in home / ".config/brotty", far, tools:
        d.mkdir(parents=True)
    (home / ".config/brotty/config.toml").write_text("" if REAL else 'machines = ["me@box"]\n')
    address = start_browser(stops)
    # From here on this process is the gateway of someone whose home is `home`. brotty's modules read where things are when
    # they're imported, so none may be before this: one that was gave these tests your board and your other machines.
    os.environ.update(HOME=str(home), TMUX_TMPDIR=str(home), FAR=str(far), PATH=f"{tools}:{os.environ['PATH']}")
    os.environ.pop("XDG_CONFIG_HOME", None)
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
