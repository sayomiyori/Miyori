#!/usr/bin/env bash
# Start a trace proxy for one upstream port.
#
#   run.sh 9003                     -> upstream 127.0.0.1:8003 (seppia)
#   run.sh 9083                     -> upstream 127.0.0.1:8083 (vision model)
#   run.sh 9081                     -> upstream 127.0.0.1:8081 (main chat model)
#   run.sh 9095 http://host:port    -> custom upstream
#
# The proxy streams answers unchanged and appends one footer line with real
# numbers: elapsed, decode tok/s, TTFT, tokens, stop reason.
set -euo pipefail
PORT="${1:?port is required}"
ROOT="${MIYORI_ROOT:-$HOME/miyori}"
PY="${PY:-$(command -v python3)}"

if [ -n "${2:-${MIYORI_TP_UPSTREAM:-}}" ]; then
  UP="${2:-$MIYORI_TP_UPSTREAM}"
  LABEL="${3:-${MIYORI_TP_LABEL:-custom}}"
else
  case "$PORT" in
    9003) UP="http://127.0.0.1:8003"; LABEL="seppia" ;;
    9081) UP="http://127.0.0.1:8081"; LABEL="local-model" ;;
    9083) UP="http://127.0.0.1:8083"; LABEL="vision-model" ;;
    9090) UP="http://127.0.0.1:9444"; LABEL="agent" ;;
    *) echo "unsupported port $PORT (expected 9003, 9081, 9083, 9090 or explicit upstream)" >&2; exit 2 ;;
  esac
fi

cd "$ROOT"
exec env MIYORI_TP_UPSTREAM="$UP" MIYORI_TP_LABEL="$LABEL" MIYORI_TP_PORT="$PORT" \
  "$PY" -m uvicorn traceproxy.trace_proxy:app --host 127.0.0.1 --port "$PORT" --no-access-log
