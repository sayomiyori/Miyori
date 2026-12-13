# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-13**, Windows bench (`D:\Programming\Miyori`, `sayomiyori/Miyori` branch `main`) + live verification on `hardpro-llm`.

## Done in this session (`T-2.1`, `T-2.2`, `T-3.1`, `T-3.2`, `T-4.2`, Studio `:8180`)

- **`T-2.1` & `T-2.2` (`328f211`) — Durable turn state & clean cancellation:**
  - Added SQLite `turns` table, immutable terminal states (`completed`/`failed`/`cancelled`/`interrupted`), startup crash recovery (`recover_interrupted_turns`), and graceful lifespan shutdown (`await cancel_all_active_turns()`).
  - Added cooperative active-turn registry (`register_turn`, `cancel_turn`, `cancel_session_turns`), `anyio.CancelScope(shield=True)` ASGI disconnect handling in `/api/chat` and `/v1/chat/completions`, synthetic `tool` error messages for cancelled mid-batch tool calls, `/api/turns*`, and PWA `AbortController` + cancel propagation (`tests/test_turns_durable_cancel.py`).
- **`T-3.1` (`e14ee6a`) — Interactive per-tool approval system:**
  - Added `permission_mode="ask"`, `classify_tool_risk`, secret-redacted `args_preview`, `/api/approvals` + `/api/approvals/{id}` with tenant isolation and `409` duplicate guard, fail-closed timeout/deny/cancel handling, `ApprovalDialog.tsx`, `"ask"` card in `SettingsDialog.tsx`, and `"Ask Mode"` badge in `ChatView.tsx` (`tests/test_tool_approvals.py`).
- **`T-3.2` (`0aba1a9`) — MCP health probes, transport circuit breaker & redacted call logs:**
  - Upgraded `agent/mcp.py` with per-`rid` stdio demultiplexing, transport-only circuit breaker (`closed`/`open`/`half_open` with epoch guard), non-destructive `health_probe()`, and a 200-entry secret-redacted ring log.
  - Added `/api/mcp/status?probe=...`, admin-only `/api/mcp/logs`, admin-only+CSRF `/api/mcp/{name}/reset`, and `mcp_health` inside `/api/tools` (`tests/test_mcp_registry_health.py`), verified live across all 5 HTTP MCP containers (`browser-fast`, `docs`, `comfy`, `onec`, `shell`).
- **`T-4.2` & `CreateStudioView.tsx` (Slice 4) — Benchmark CLI & GPU 2 Media Router UI:**
  - Added `bin/miyori-bench.py` (`--mode raw|agent|mcp|all`, `--runs`, `--warmup`, median + p95 JSON/Markdown reports, `--baseline` + `--fail-regression-pct` exit code `2`) + `tests/test_bench_cli.py`.
  - Upgraded `CreateStudioView.tsx` for `GPU 2 · Media Router :8180` (`image`/`video`/`upscale`, `ROUTER_MODELS` presets `flux2-klein`/`z-image-turbo`/`minimax-h3`/`minimax-h3-fast`/`wan2.2-a14b`/`wan2.2-5b`/`pulse2x`..`artegra-v6`, video `frames`, upscale `2x`/`4x`, gallery quick-upscale action, plus `api_media_generate` media-path normalization and FastMCP error promotion).
  - Updated `TASK-QUEUE.md`, `ROADMAP.md`, `CURRENT-STATE.md`, `PROJECT-MAP.md`, and `HANDOFF.md`.

## Verified

```
Windows (D:\Programming\Miyori, Python 3.14.0, 2026-12-13):
.\.venv\Scripts\python.exe -m pytest -q                                -> 182 passed, 4 skipped
.\.venv\Scripts\python.exe -m compileall -q agent gateway models hub traceproxy bin -> exit 0
cd web && npx tsc --noEmit --incremental false                         -> exit 0

Linux (hardpro-llm, ~/miyori-repo/.venv, Python 3.12.3, 2026-12-13):
- At 328f211 (Slice 1): 171 passed, 2 skipped; next build OK; /healthz=200, :8080=200, /api/turns=200
- At e14ee6a (Slice 2): 177 passed, 2 skipped; next build OK; /healthz=200, :8080=200, /api/approvals=200
- At 0aba1a9 (Slice 3): 182 passed, 2 skipped; /healthz=200, /api/mcp/status?probe=1=200 (5/5 closed, probe_ok=True), /api/mcp/logs=200
```

## Not verified

- Physical box reboot recovery (`T-1.2` tail, deferred to maintenance window).
- Live interactive browser click-through of `ApprovalDialog.tsx` and the updated `CreateStudioView.tsx` UI (typechecked & compiled cleanly; backend endpoints & `next build` verified live).
- Maintainer host ops (`O-1`..`O-3`), Temporal (`Phase 2` multi-worker), ToolHive (`Phase 3`), OTel/Grafana/Langfuse (`T-4.1`), review lane live endpoint (`T-3.6`), and `T-5.1` device agents.

## Next step

1. **`T-3.6`** (configure live `qwen4-review` provider endpoint/key in `providers.json` on `hardpro-llm`) or **`T-4.1`** (OTel/structured turn logs + Grafana/Langfuse dashboards) + maintainer ops **`O-1..O-3`**.

## Two machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on, break work by area (the rig owns measurements and systemd runtime state, the bench owns code, docs, and config), never leave one machine with uncommitted edits while working on the other. Full rules: `DEVELOPMENT.md` ("Two machines").
