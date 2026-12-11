#!/usr/bin/env bash
# Scenario C in one command, on the rig.
#
#   AGENT=http://127.0.0.1:9444 \
#   UI=http://127.0.0.1:8080 \
#   RUNS=3 ./experiments/02-three-way/run-c.sh
#
# What it does, in order:
#   1. preflight: the agent and LibreChat must answer before anything is timed
#   2. start tap.py between LibreChat and the agent (one JSONL line per request)
#   3. agent leg: bench_three.py --scenario tap, same shape as A and B
#   4. UI leg: ui_bench.py, browser timings, overhead computed against the tap log
#   5. report: benchmarks/0.3/c-<date>.md from the two JSONs
#
# The prompt is one string for both legs. Two legs, two prompts, two questions.
set -euo pipefail

cd "$(dirname "$0")/../.."

PROMPT=${PROMPT:-"Write a Python function that merges two sorted lists into one sorted list. Return the code only, with a short docstring."}
RUNS=${RUNS:-3}
MODE=${MODE:-warm}
MAX_TOKENS=${MAX_TOKENS:-3072}
AGENT=${AGENT:-http://127.0.0.1:9444}
UI=${UI:-http://127.0.0.1:8080}
TAP_LISTEN=${TAP_LISTEN:-127.0.0.1:9100}
OUT=${OUT:-benchmarks/0.3}
PY=${PY:-python3}
STAMP=$(date -u +%Y-%m-%d)
TAP_LOG="$OUT/c-tap-$STAMP.jsonl"
AGENT_JSON="$OUT/c-agent-$STAMP.json"
UI_JSON="$OUT/c-ui-$STAMP.json"
REPORT="$OUT/c-$STAMP.md"

mkdir -p "$OUT"

say() { printf '%s\n' "$*" >&2; }

# --- 1. preflight -------------------------------------------------------------
# 401/403 is a pass: the port answers, credentials are the next thing to fix.
check_port() {
  local url=$1 label=$2 code
  code=$(curl -s -o /dev/null -w '%{http_code}' -m 5 "$url" 2>/dev/null || true)
  case "$code" in
    200|204|301|302|401|403) say "preflight: $label ok (HTTP $code)" ;;
    *) say "preflight: $label at $url answered '${code:-no answer}' - fix that before timing anything"
       exit 1 ;;
  esac
}

check_port "$AGENT/v1/models" "agent"
check_port "$UI/" "librechat"
command -v "$PY" >/dev/null || { say "no python at PY=$PY"; exit 1; }
"$PY" -c 'import playwright' 2>/dev/null || {
  say "playwright is missing: pip install playwright && playwright install chromium"
  exit 1; }

[ -f experiments/02-three-way/selectors.json ] || say \
  "warning: selectors.json missing, ui_bench.py falls back to selectors.example.json"

# --- 2. tap between LibreChat and the agent ------------------------------------
: >"$TAP_LOG"
"$PY" experiments/02-three-way/tap.py \
  --listen "$TAP_LISTEN" --upstream "$AGENT" --log "$TAP_LOG" &
TAP_PID=$!
trap 'kill "$TAP_PID" 2>/dev/null || true' EXIT

for _ in $(seq 1 50); do
  if curl -s -o /dev/null -m 1 "http://${TAP_LISTEN}/v1/models" 2>/dev/null; then break; fi
  kill -0 "$TAP_PID" 2>/dev/null || { say "tap died on start"; exit 1; }
  sleep 0.2
done

# --- 3. agent leg -------------------------------------------------------------
say "agent leg: $RUNS x $MODE through the tap"
set +e
"$PY" experiments/02-three-way/bench_three.py \
  --scenario tap --prompt "$PROMPT" --runs "$RUNS" --mode "$MODE" \
  --max-tokens "$MAX_TOKENS" --json "$AGENT_JSON"
AGENT_RC=$?
set -e
[ "$AGENT_RC" -eq 0 ] || say "warning: agent leg exited $AGENT_RC, the report will say so"

# --- 4. UI leg ----------------------------------------------------------------
say "UI leg: $RUNS browser runs against $UI"
say "first time only: python experiments/02-three-way/ui_bench.py --login"
set +e
"$PY" experiments/02-three-way/ui_bench.py \
  --url "$UI" --prompt "$PROMPT" --runs "$RUNS" --tap-log "$TAP_LOG" --json "$UI_JSON"
UI_RC=$?
set -e
[ "$UI_RC" -eq 0 ] || say "warning: UI leg exited $UI_RC (login, selectors, or a timeout)"

# --- 5. report ----------------------------------------------------------------
"$PY" experiments/02-three-way/report_c.py \
  --agent "$AGENT_JSON" --ui "$UI_JSON" --out "$REPORT" \
  --note "Host: $(hostname 2>/dev/null || echo unknown). Agent ${AGENT}, UI ${UI}, tap ${TAP_LISTEN}."

say ""
say "report:  $REPORT"
say "raw:     $AGENT_JSON"
say "         $UI_JSON"
say "tap log: $TAP_LOG"
say ""
say "Two numbers decide the UI question: the agent-leg TTFT and the UI overhead above it."
say "If either leg failed, the report says 'missing' - do not read that as zero."
