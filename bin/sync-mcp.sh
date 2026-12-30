#!/usr/bin/env bash
# Build agent/mcp.json from workspace/mcp/servers.json plus local defaults.
# Nothing secret lives here: credentials belong in the env file, not in JSON.
set -euo pipefail
ROOT="${MIYORI_ROOT:-$HOME/miyori}"
WS="${MIYORI_WORKSPACE:-$ROOT/workspace}"
DST="$ROOT/agent/mcp.json"

# The source list is the rig's single source of truth when it is deployed next to
# the daemon: config/mcp/servers.json. A workspace copy still wins if it exists,
# because that is the shape the agent has always read.
CORE_SRC="$ROOT/config/mcp/servers.json"
SRC="${MIYORI_MCP_SERVERS:-}"
if [ -z "$SRC" ]; then
  if [ -f "$WS/mcp/servers.json" ]; then
    SRC="$WS/mcp/servers.json"
  else
    SRC="$CORE_SRC"
  fi
fi
if [ ! -f "$SRC" ]; then
  echo "no server list at $SRC" >&2
  exit 1
fi
PY="${PY:-$(command -v python3)}"

export PATH="$ROOT/.venv/bin:$WS/mcp/node_modules/.bin:$HOME/.local/bin:$HOME/hardpro/tools/node/bin:$ROOT/tools/node/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

echo "mcp source: $SRC"
"$PY" - "$SRC" "$CORE_SRC" "$DST" "$WS" <<'PYEOF'
import json, os, shutil, sys
src, core_src, dst, ws = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
def _load_servers(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return dict(json.load(fh).get("servers") or {})
    except (OSError, ValueError):
        return {}

servers = _load_servers(src)
if os.path.abspath(src) != os.path.abspath(core_src) and os.path.isfile(core_src):
    # Ensure core sidecar defaults (timeout_ms, auth, url) from config/mcp/servers.json
    # are not shadowed by an older workspace bundle export.
    core_servers = _load_servers(core_src)
    for cname, cspec in core_servers.items():
        if not isinstance(cspec, dict):
            continue
        cur = servers.get(cname)
        if not isinstance(cur, dict):
            servers[cname] = cspec
            continue
        merged = dict(cspec)
        merged.update({k: v for k, v in cur.items() if v is not None})
        if cspec.get("auth") and not cur.get("auth"):
            merged["auth"] = cspec["auth"]
        if cspec.get("timeout_ms") and int(cur.get("timeout_ms") or 0) < int(cspec["timeout_ms"]):
            merged["timeout_ms"] = cspec["timeout_ms"]
        servers[cname] = merged

out = {"servers": {}}
skipped = []
for name, spec in servers.items():
    if not isinstance(spec, dict) or spec.get("disabled"):
        reason = spec.get("reason") if isinstance(spec, dict) else "invalid"
        skipped.append(f"{name}: {reason or 'disabled'}")
        continue
    url = spec.get("url")
    if url:
        entry = {"transport": spec.get("transport") or "streamable-http", "url": url}
        for key in ("auth", "headers", "timeout_ms", "env", "sandbox", "image", "network"):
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
    raw_args = [ws if str(a) == "/workspace" else str(a) for a in (spec.get("args") or [])]
    entry = {"command": cmd, "args": raw_args, "env": spec.get("env") or {}}
    for key in ("timeout_ms", "cwd", "sandbox", "image", "network"):
        if spec.get(key):
            entry[key] = spec[key]
    out["servers"][name] = entry

os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
tmp = f"{dst}.{os.getpid()}.tmp"
try:
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, dst)
finally:
    if os.path.exists(tmp):
        os.unlink(tmp)
print("mcp enabled:", ", ".join(out["servers"]) or "none")
for item in skipped:
    print("  -", item)
PYEOF

if systemctl --user is-active miyori-agent.service >/dev/null 2>&1; then
  systemctl --user restart miyori-agent.service
  echo "agent restarted"
fi
