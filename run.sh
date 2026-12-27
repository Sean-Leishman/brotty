#!/bin/sh
# Usage: ./run.sh "<task>" [run-name]  — one headless brotty run, logged under runs/<name>/
# What only your brotty may do or must know goes in ~/.config/brotty/agent/: settings.json is merged into agent/settings.json,
# mcp.json adds or replaces servers in agent/mcp.json, and SYSTEM.md follows agent/SYSTEM.md.
REPO=$(cd "$(dirname "$0")" && pwd)
YOURS="$HOME/.config/brotty/agent"
NAME=${2:-$(date +%Y%m%d-%H%M%S)}
export BROTTY_RUN_DIR="$REPO/runs/$NAME"; mkdir -p "$BROTTY_RUN_DIR"
printf '%s' "$1" > "$BROTTY_RUN_DIR/task.txt"
# brotty starts in its scratch space, not this repo, so it cannot edit its own rules.
mkdir -p "$HOME/brotty-scratch" && cd "$HOME/brotty-scratch" || exit 1
TOOLS="Read,Glob,Grep,Edit,Write"
EXTRA=""
if [ -n "${BROTTY_LIGHT:-}" ]; then
  # A light agent has no desktop: no host tools at all; it works in its container via `shell`.
  TOOLS=""
  EXTRA="You have no desktop: no screen, browser or click tools. Work through the shell tool, which runs in your own container in /home/agent/work (files persist there; network goes through the site allowlist)."
fi
# Shell commands only with the sandbox that confines them (bubblewrap + socat). Without it,
# drop Bash and the sandbox requirement so file and screen tools still work.
SANDBOX=True
if [ -n "${BROTTY_LIGHT:-}" ]; then
  :
elif command -v bwrap >/dev/null && command -v socat >/dev/null; then
  TOOLS="$TOOLS,Bash"
else
  SANDBOX=False
fi
SETTINGS=$(python3 - "$REPO/agent/settings.json" "$YOURS/settings.json" <<PY
import json, os, sys
def merge(a, b):  # lists are joined, so yours can't drop a rule by leaving it out
    if isinstance(a, dict):
        return {**a, **{k: merge(a[k], v) if k in a else v for k, v in b.items()}}
    return a + b if isinstance(a, list) else b
ours, yours = sys.argv[1:]
s = merge(json.load(open(ours)), json.load(open(yours)) if os.path.exists(yours) else {})
s["sandbox"]["enabled"] = $SANDBOX
print(json.dumps(s))
PY
) || exit 1
MCP="$BROTTY_RUN_DIR/mcp.json"
python3 - "$REPO" "$YOURS/mcp.json" "$MCP" <<'PY' || exit 1
import json, os, sys
repo, yours, out = sys.argv[1:]
# The browser tools run in this agent's container (the gateway sets BROTTY_CONTAINER).
m = json.loads(open(f"{repo}/agent/mcp.json").read().replace("@REPO@", repo).replace('"brotty-desktop"', json.dumps(os.environ.get("BROTTY_CONTAINER") or "brotty-desktop")))
if os.path.exists(yours):
    m["mcpServers"].update(json.load(open(yours))["mcpServers"])
if os.environ.get("BROTTY_LIGHT"):  # no browser to drive
    m["mcpServers"].pop("browser")
json.dump(m, open(out, "w"))
PY
start=$(date +%s)
claude -p "$1" ${BROTTY_RESUME:+--resume $BROTTY_RESUME} \
  --mcp-config "$MCP" --strict-mcp-config \
  --settings "$SETTINGS" \
  --tools "$TOOLS" \
  --append-system-prompt "$(cat "$REPO/agent/SYSTEM.md" "$YOURS/SYSTEM.md" 2>/dev/null)
$EXTRA" \
  --max-budget-usd "${BROTTY_TASK_CAP_USD:-2}" \
  --output-format stream-json --verbose > "$BROTTY_RUN_DIR/stream.jsonl"
echo "wall_s=$(( $(date +%s) - start ))" > "$BROTTY_RUN_DIR/wall.txt"
tail -1 "$BROTTY_RUN_DIR/stream.jsonl"
