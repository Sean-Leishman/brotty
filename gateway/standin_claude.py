"""A stand-in for Claude Code in a terminal, for test_page.py. It draws what brotty reads, as Claude Code 2.1.358 draws it: to the
window's width, again whenever that changes, with only the end of a question that's too tall. A message that says "Run exactly
this with Bash and nothing else: …" makes it ask for permission, and it runs the command only when it gets that.

`test_page.py --real` runs the same tests with the real one, and so says when this no longer looks like it."""
import json, os, re, select, signal, subprocess, sys, termios, textwrap, time, tty, uuid
from pathlib import Path

HOME, CWD, SID = Path.home() / ".claude", os.getcwd(), str(uuid.uuid4())
LOG = HOME / "projects" / re.sub(r"[^A-Za-z0-9]", "-", CWD) / f"{SID}.jsonl"
LINK = "\x1b[38;5;248m\x1b]8;id=x;https://code.claude.com/docs\x1b\\Learn more\x1b[39m\x1b]8;;\x1b\\"
TRUST = ["No, exit", "Yes, I trust this folder"]
said, typed, asking, at = [], "", "trust", 0  # asking: "trust", or the command it wants to run
stash = ""  # what ctrl+s put aside
queue, done_at = [], 0  # done_at: when it has finished what it's working on


def note(role, content, **more):
    with LOG.open("a") as f:
        f.write(json.dumps({"type": role, "message": {"content": content}, "cwd": CWD, **more}, separators=(",", ":")) + "\n")


def draw(*_):
    w, h = os.get_terminal_size()
    if asking == "trust":
        lines = ["─" * w, " Trust this folder?", f" {CWD}", "", f" Files here can run code without asking. {LINK}", "",
                 *(f" {'❯' if i == at else ' '} {a}" for i, a in enumerate(TRUST)), "", " enter to confirm · esc to cancel"]
    elif asking:
        fold = lambda text, first, rest: textwrap.wrap(text, w - 1, initial_indent=first, subsequent_indent=rest)
        command = fold(asking, " ", " ")
        lines = [*said, "─" * w, " Bash command", " Do as it says", "╌" * w,
                 *(command if len(command) == 1 else fold(asking, " │ ", " │  ")), "╌" * w, " Do you want to proceed?", " ❯ 1. Yes",
                 *fold(f"2. Yes, and always allow access to {CWD} from this project", "   ", "      "),
                 *fold("3. Yes, and switch to auto mode · auto mode handles these prompts for you", "   ", "      "),
                 "   4. No", "", " tab to amend · esc to cancel"]
    else:
        waits = [l for q in queue for l in ("", f"❯ {q}")] + ["  ⎿  Queued · ctrl+x ctrl+s to send now"] if queue else []
        lines = [*said, *waits, "", *(["✢ Zigzagging… (2s)"] if done_at else []), "─" * w, *f"❯\xa0{typed[-(w - 4):]}".split("\n"), "─" * w,
                 "  ⏸ manual mode on · " + ("esc to interrupt" if done_at else "? for shortcuts")]
    sys.stdout.write("\x1b[2J\x1b[H" + "\r\n".join(lines[-h:]))
    sys.stdout.flush()


def queued(operation, **more):
    with LOG.open("a") as f:
        f.write(json.dumps({"type": "queue-operation", "operation": operation, **more}, separators=(",", ":")) + "\n")


def says(text):
    said.append(f"● {text}")
    note("assistant", [{"type": "text", "text": text}])


def hears(text):
    global asking, done_at
    said.append(f"❯ {text}")
    note("user", text)
    if command := re.fullmatch(r"Run exactly this with Bash and nothing else: (.*)", text):
        asking = command[1]
        note("assistant", [{"type": "tool_use", "id": f"t{len(said)}", "name": "Bash", "input": {"command": asking, "description": "Do as it says"}}])
    elif text.startswith("Write the numbers"):
        done_at = time.time() + 4
    else:
        says(f"You said: {text}")


def answered(yes):
    global asking
    command, asking = asking, None
    out = subprocess.run(command, shell=True, capture_output=True, text=True).stdout if yes else "The user doesn't want to proceed."
    note("user", [{"tool_use_id": f"t{len(said)}", "type": "tool_result", "content": out}])
    if yes:
        says("I ran it.")
    else:
        note("user", [{"type": "text", "text": "[Request interrupted by user for tool use]"}])


def key(k):
    global typed, stash, asking, at
    if asking == "trust":
        if k in ("\x1b[A", "\x1b[B"):
            at = (at + (1 if k == "\x1b[B" else -1)) % 2
        elif k == "\r":
            if not at:
                sys.exit()
            asking = None
    elif asking:
        if k in "1234" or k == "\x1b":
            answered(k in "123")
    elif k == "\r":
        text, typed, stash = typed, stash, ""
        if text and done_at:
            queue.append(text)
            queued("enqueue", content=text)
        elif text:
            hears(text)
    elif k == "\x13":
        stash, typed = typed, ""
    elif k == "\n":
        typed += k
    elif k == "\x15":  # a line at a time, and the line's own end is one more
        typed = typed[:-1] if typed.endswith("\n") else typed[:typed.rfind("\n") + 1]
    elif k >= " ":
        typed += k


for folder in (HOME / "sessions", LOG.parent):
    folder.mkdir(parents=True, exist_ok=True)
(HOME / "sessions" / f"{os.getpid()}.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": SID, "cwd": CWD, "name": "claude"}))
before = termios.tcgetattr(0)
tty.setraw(0)
signal.signal(signal.SIGWINCH, draw)
try:
    draw()
    while True:
        if select.select([0], [], [], 0.2)[0]:
            for k in re.findall(r"\x1b\[.|.", os.read(0, 65536).decode(errors="replace").replace("\x1bO", "\x1b["), re.S):  # tmux sends an arrow either way
                key(k)
            if asking == "trust":
                time.sleep(0.4)  # a busy machine: what a key did shows only later
        elif not done_at:
            continue
        elif time.time() > done_at:
            done_at = 0
            says("one, two, three")
            while queue:
                queued("dequeue")
                hears(queue.pop(0))
        elif time.time() > done_at - 1 and len(queue) > 1:
            text = queue.pop(0)
            queued("remove", content=text, reason="absorbed_mid_turn")
            note("attachment", None, attachment={"type": "queued_command", "prompt": text, "origin": {"kind": "human"}})
            said.append(f"❯ {text}")
        draw()
finally:
    termios.tcsetattr(0, termios.TCSADRAIN, before)
