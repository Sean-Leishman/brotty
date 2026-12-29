"""Run: python3 bin/test_agent_lane.py

Real git, jj and tmux (its own server) in a temporary home, with stand-ins for the agents, agenmux and ssh.
"""
import os
import pathlib
import pty
import re
import subprocess
import tempfile
import time

LANE = pathlib.Path(__file__).with_name("agent-lane")
failures = []


def check(what, ok):
    print("ok  " if ok else "FAIL", what)
    if not ok:
        failures.append(what)


def script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(0o755)


with tempfile.TemporaryDirectory() as tmp:
    home = pathlib.Path(tmp)
    states = home / "states"
    states.write_text("")
    # Agents are idle unless a test puts "<pane> <state>" in states.
    script(home / ".tmux/plugins/agenmux/target/release/agenmux", f'''
        tmux list-panes -a -F '#{{pane_id}} #{{pane_current_command}}' | while read -r pane agent; do
            state=$(grep "^$pane " {states} | cut -d' ' -f2)
            printf '%s\\tt:1.0\\t%s\\t%s\\n' "$pane" "$agent" "${{state:-idle}}"
        done''')
    # Another machine: the home folder of this one, with no tmux pane to open windows next to.
    script(home / "bin/ssh", 'while [[ $1 == -o ]]; do shift 2; done; cd && env -u TMUX_PANE sh -c "$2"\n')
    script(home / "bin/claude", 'printf %s "${@: -1}" > "$HOME/prompt"; printf %s "$2" > "$HOME/name"; cat "$HOME/screen" 2>/dev/null; exec -a claude python3 -c "import time; time.sleep(60)"\n')
    env = {**os.environ, "HOME": tmp, "PATH": f"{home}/bin:{os.environ['PATH']}", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "JJ_CONFIG": "/dev/null", "JJ_USER": "t", "JJ_EMAIL": "t@t"}
    env.pop("TMUX", None)

    def run(*cmd, cwd=home):
        return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=20)

    def tmux(*args):
        return run("tmux", "-L", f"agent-lane-test-{os.getpid()}", *args)

    def in_lanes():
        return tmux("list-windows", "-t", "=git-repo lanes", "-F", "#{window_name}").stdout.split()

    def windows():
        return tmux("list-windows", "-a", "-F", "#{window_name}").stdout.split()

    tmux("-f", "/dev/null", "new-session", "-d", "-s", "t", "-x", "100", "-y", "30")
    env["TMUX"] = tmux("display", "-p", "#{socket_path},#{pid},0").stdout.strip()
    env["TMUX_PANE"] = tmux("list-panes", "-F", "#{pane_id}").stdout.strip()
    try:
        for vcs in ("git", "jj"):
            repo = home / "Projects" / f"{vcs}-repo"
            repo.mkdir(parents=True)
            run("git", "init", "-q", cwd=repo)
            (repo / "a.txt").write_text("a\n")
            run("git", "add", ".", cwd=repo)
            run("git", "commit", "-qm", "init", cwd=repo)
            if vcs == "jj":
                run("jj", "git", "init", "--colocate", cwd=repo)
            lane = home / "Projects/.worktrees" / repo.name / "one"

            def agent_lane(*args):
                return run(str(LANE), *args, cwd=repo)

            pane = agent_lane("new", "one", "claude", "hi").stdout.split(" ")[0]
            time.sleep(0.7)
            check(f"{vcs}: new gives the lane the repo's files and a window", (lane / "a.txt").exists() and "one" in windows())

            (lane / "b.txt").write_text("b\n")
            check(f"{vcs}: done keeps uncommitted edits", agent_lane("done", "one").returncode and (lane / "b.txt").exists())

            if vcs == "git":
                run("git", "add", ".", cwd=lane)
                run("git", "commit", "-qm", "b", cwd=lane)
                check("git: done keeps unmerged commits", agent_lane("done", "one").returncode and lane.exists())
                run("git", "merge", "-q", "one", cwd=repo)
            else:
                run("jj", "new", "one@", cwd=repo)

            for state in "working", "background":
                states.write_text(f"{pane} {state}\n")
                check(f"{vcs}: done leaves a {state} agent alone", agent_lane("done", "one").returncode and lane.exists())
            states.write_text("")

            finished = agent_lane("done", "one")
            check(f"{vcs}: done removes a merged lane and its window {finished.stderr if finished.returncode else ''}",
                  not finished.returncode and not lane.exists() and "one" not in windows())
            check(f"{vcs}: the merged work is in the repo", (repo / "b.txt").exists())

        def on_other(*args):
            return run(str(LANE), "--on", "other:Projects/git-repo", *args)

        prompt = "fix the 'login'\n\"$HOME\" isn't a path!"
        far_pane = on_other("new", "far", "claude", prompt).stdout.split(" ")[0]
        second = on_other("new", "far2", "claude", prompt)
        time.sleep(0.7)
        check(f"--on: lanes open in one session there {second.stderr if second.returncode else ''}",
              in_lanes() == ["far", "far2"])
        check("--on: the prompt arrives as written", (home / "prompt").read_text() == prompt)
        (home / "Projects/.worktrees/git-repo/far/c.txt").write_text("c\n")
        check("--on: a refusal there fails here", on_other("done", "far").returncode)

        def listed():
            lines = run(str(LANE), "list").stdout.splitlines()
            return sorted(tuple(re.split(" {2,}", line)[i] for i in (3, 1, 2)) for line in lines)

        states.write_text(f"{far_pane} working\n")
        check(f"list has each open lane once, with its state {listed()}",
              listed() == [("far", "working", "other:Projects/git-repo"), ("far2", "idle", "other:Projects/git-repo")])
        states.write_text("")
        (home / "Projects/.worktrees/git-repo/far/c.txt").unlink()
        on_other("done", "far")
        check("list drops a lane once it's done", [lane for lane, _, _ in listed()] == ["far2"])

        (home / "screen").write_text("Trust this folder?\n› 1. Yes\n  2. No\n")
        agent_lane("new", "menu", "claude")
        time.sleep(0.7)
        check("send doesn't answer an agent's question", agent_lane("send", "menu", "hi").returncode)
        check("done rejects a path as a lane name", agent_lane("done", "../jj-repo").returncode and repo.exists())

        repo = home / "Projects/git-repo"
        agent_lane("meta", "anim")
        agent_lane("new", "anim-lineout", "claude")
        time.sleep(0.7)
        check(f"meta: the orchestrator joins the lanes, and each says which it is {in_lanes()}",
              sorted(in_lanes()) == ["anim-lineout", "far2", "orchestrator-anim"] and (home / "name").read_text() == "lane: anim-lineout")
        env["TMUX_PANE"] = tmux("new-window", "-dP", "-F", "#{pane_id}").stdout.strip()
        check("meta: a second orchestrator hears of the first", agent_lane("meta", "play").stdout == "already here: meta-anim\n")

        # An agent alone in its tmux session, which someone is looking at, with tmux set to detach them if that session ends.
        repo = home / "Projects/jj-repo"
        tmux("set", "-g", "detach-on-destroy", "on")
        env["TMUX_PANE"] = boss = tmux("new-session", "-dP", "-F", "#{pane_id}", "-s", "alone", "-c", str(repo), "claude").stdout.strip()
        sock = f"agent-lane-test-{os.getpid()}"
        viewer, _ = pty.fork()
        if not viewer:
            os.execvpe("tmux", ["tmux", "-L", sock, "attach", "-t", "alone"],
                       {**{k: v for k, v in env.items() if k not in ("TMUX", "TMUX_PANE")}, "TERM": "xterm-256color"})
        time.sleep(1)
        made = agent_lane("new", "solo", "claude").stdout
        side = lambda: tmux("list-panes", "-s", "-t", "=jj-repo lanes", "-F", "#{window_name} #{@meta}").stdout.splitlines()[1:]  # after "menu", from before
        check(f"new: the agent that starts a lane is its orchestrator, beside it {side()}", side() == ["orchestrator meta", "solo "] and made.startswith("%") and made.count("\n") == 1)
        check("new: who was looking at it still is", tmux("list-clients", "-F", "#{session_name} #{pane_id}").stdout.strip() == f"jj-repo lanes {boss}")
        by = lambda made: tmux("display", "-pt", made.split(" ")[0], "#{@by}").stdout.strip()
        far = agent_lane("--on", "other:Projects/git-repo", "new", "far", "claude").stdout
        check(f"new: a lane says who started it, on another machine too {by(made)!r} {by(far)!r}", by(made) == by(far) == f"meta {repo}")
        env["TMUX_PANE"] = tmux("new-session", "-dP", "-F", "#{pane_id}", "-s", "second", "-c", str(repo), "claude").stdout.strip()
        time.sleep(0.7)
        second = agent_lane("new", "more", "claude")
        check("new: a second one is told of the first and stays where it is", "already here: meta" in second.stderr and second.stdout.startswith("%") and "orchestrator" not in tmux("list-windows", "-t", "=second", "-F", "#{window_name}").stdout)
        env["TMUX_PANE"] = made.split(" ")[0]
        agent_lane("new", "inner", "claude")
        check(f"new: a lane that starts one stays a lane {side()}", side() == ["orchestrator meta", "solo ", "more ", "inner "])

        (home / ".tmux/plugins/agenmux/target/release/agenmux").unlink()
        (home / "screen").unlink()
        pane = agent_lane("new", "bare", "claude").stdout.split(" ")[0]
        time.sleep(0.7)
        said = home / ".claude/sessions/1.json"
        said.parent.mkdir(parents=True)
        for status, state in ("busy", "working"), ("shell", "working"), ("idle", "idle"):
            said.write_text(f'{{"pid":1,"tmux":"git-repo lanes:@1.{pane}","status":"{status}"}}')
            shown = agent_lane("show", "bare").stdout.splitlines()[0]
            check(f"without agenmux, a Claude that says it's {status} is {state}: {shown}", shown == f"bare: {state}")
        for agent in ("pi", "opencode"):
            script(home / "bin" / agent, f'echo "${{@: -1}}"; exec -a {agent} python3 -c "import time; time.sleep(60)"\n')
            started = agent_lane("new", "dispatch", agent, "pack orders")
            time.sleep(0.5)
            shown = agent_lane("show", "dispatch").stdout
            check(f"{agent} takes over a lane with the prompt", not started.returncode and "dispatch: idle" in shown and "pack orders" in shown)
    finally:
        tmux("kill-server")

print(f"{len(failures)} failed")
raise SystemExit(1 if failures else 0)
