#!/usr/bin/env bash
# Build agent/mcp.json from workspace/mcp/servers.json plus local defaults.
# Nothing secret lives here: credentials belong in the env file, not in JSON.
set -euo pipefail
ROOT="${MIYORI_ROOT:-$HOME/miyori}"
WS="$ROOT/workspace"
DST="$ROOT/agent/mcp.json"

# The source list is the rig's single source of truth when it is deployed next to
# the daemon: config/mcp/servers.json. A workspace copy still wins if it exists,
# because that is the shape the agent has always read.
SRC="${MIYORI_MCP_SERVERS:-}"
if [ -z "$SRC" ]; then
  if [ -f "$WS/mcp/servers.json" ]; then
    SRC="$WS/mcp/servers.json"
  else
    SRC="$ROOT/config/mcp/servers.json"
  fi
fi
if [ ! -f "$SRC" ]; then
  echo "no server list at $SRC" >&2
  exit 1
fi
PY="${PY:-$(command -v python3)}"

export PATH="$ROOT/tools/node/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

"$PY" - "$SRC" "$DST" "$WS" <<'PYEOF'
import json, shutil, sys
src, dst, ws = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    servers = (json.load(open(src, encoding="utf-8")).get("servers") or {})
except (OSError, ValueError):
    servers = {}

out = {"servers": {}}
skipped = []
for name, spec in servers.items():
    if spec.get("disabled"):
        skipped.append(f"{name}: {spec.get('reason') or 'disabled'}")
        continue
    url = spec.get("url")
    if url:
        entry = {"transport": spec.get("transport") or "streamable-http", "url": url}
        for key in ("auth", "headers", "timeout_ms", "env"):
            if spec.get(key):
                entry[key] = spec[key]
        out["servers"][name] = entry
        continue
    cmd = spec.get("command")
    if not cmd:
        skipped.append(f"{name}: missing command and url")
        continue
    if shutil.which(cmd) is None:
        skipped.append(f"{name}: no binary {cmd}")
        continue
    out["servers"][name] = {"command": cmd, "args": spec.get("args") or [],
                            "env": spec.get("env") or {}}

# Local defaults that work without any external service.
defs = {
    "filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", ws]},
    "memory": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory"]},
}
if shutil.which("npx"):
    for name, spec in defs.items():
        out["servers"].setdefault(name, spec)
else:
    skipped.append("filesystem/memory: no npx (node)")

json.dump(out, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("mcp enabled:", ", ".join(out["servers"]) or "none")
for item in skipped:
    print("  -", item)
PYEOF

if systemctl --user is-active miyori-agent.service >/dev/null 2>&1; then
  systemctl --user restart miyori-agent.service
  echo "agent restarted"
fi
