# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-15**, Windows bench (`D:\Programming\Miyori`, `sayomiyori/Miyori` branch `main`, base verified commit `aa4920b`).

## Current Verified State (Where We Stopped)

### Windows Bench (`D:\Programming\Miyori`, Python 3.14.0)
- `.\.venv\Scripts\python.exe -m pytest -q` -> **`204 passed, 4 skipped`**
- `.\.venv\Scripts\python.exe -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp` -> **exit `0`**
- `cd web && npx tsc --noEmit --incremental false` -> **exit `0`**
- `unslop-anything` `detect.js` -> **`0` noticeable** (`11 minor` in `web/src`, `4 minor` in `agent/ui.html`); `DESIGN.md` shipped
- GitHub SEO updated (`sayomiyori/Miyori` description + 20 discovery topics), SVG badges & docs synced (`204 Win / 206 Linux`)

### Live Rig (`hardpro-llm`, Python 3.12.3, `~/miyori-repo/.venv`, checked at `aa4920b`)
- `pytest -q` -> **`206 passed, 2 skipped`**, `compileall` -> **exit `0`**
- `config/mcp`: all 5 Python FastMCP containers rebuilt and running (`miyori-mcp-{comfy,docs,media,onec,shell}`), `miyori-mcp-browser` (`Obscura --slim` `:9100`) running (`sha256:75d13c945fd13596575cc26ac256944650834d7dea343a1a0b4f94d2098afe0d`)
- `web/`: production `next build` completed (`Route /: 425 kB`)
- `systemd --user`: all 4 units active (`miyori-agent`, `miyori-hub`, `miyori-web`, `miyori-gateway`)
- Health & model check: `MIYORI_MODELS_FILE=config/miyori/profiles.json bin/miyori-model.py check` (`ok: true`), `:9444/healthz` (`200`), `:9443/healthz` (`200`), `:8180/health` (`200`), `:8080/` (`HTTP 200`), `:8775/agent/healthz` (`HTTP 200`), `:8775/hub/healthz` (`HTTP 200`)
- `bin/miyori-bench.py --mode all --runs 2 --warmup 1 --no-write`: `raw` (`140.06 tok/s`, `16.32 ms`), `agent` (`79.5 ms`), `mcp` (`0.97 ms` median)
- **GPU isolation:** `GPU 0` `20,285 MiB` (`seppia :8003`), **`GPU 1` untouched at `4 MiB`**, `GPU 2` `17,060 MiB` (`media_router :8180`)

## Not Verified Yet

1. **Interactive browser click-through** on `Settings -> Tools/MCP (Probe/Reset/Call log)` and `CreateStudioView (:8180)`: home check on `http://127.0.0.1:18080/` returned `net::ERR_CONNECTION_REFUSED` because the local Windows SSH tunnel was closed (`:8080` and `:8775` returned `HTTP 200` on `hardpro-llm`).
2. **Live `mcp-comfy` -> `gen_video` under a `member` user**: verified by unit/integration tests with RPC mocks after container rebuild, not via a live `GPU 2` video run.
3. **Physical host reboot (`T-1.2` tail)** and maintainer ops (`O-1`, `O-2`).

## Ordered Backlog Blueprint (Continue From Here)

Execute one bounded slice at a time with tests + adversarial checks:

1. **Live UI Smoke + `O-3` Obscura Digest Pin:**
   - Open `:8080` / `:8775` (or SSH tunnel) and inspect `Settings -> Tools/MCP` (`Probe` + redacted logs) and `CreateStudioView`.
   - Pin `mcp-browser` in `config/mcp/docker-compose.yml` to the verified rig digest:
     `h4ckf0r0day/obscura@sha256:75d13c945fd13596575cc26ac256944650834d7dea343a1a0b4f94d2098afe0d`.
2. **`T-3.6` Review Lane (`ask_model` + `agent/providers.py`) & Rough Edge `#4` (`/v1/chat/completions` `include_usage`):**
   - Route `ask_model` (`agent/tools.py:667-703`) through `agent/providers.py` when targeting `api:<provider>:<model>` (supporting native Anthropic `/v1/messages` + OpenAI-compatible presets) or configured `review_model` (`providers.json`, admin `POST /api/providers/review` + Settings selector).
   - Enforce `models_module.assert_fits` in `ask_model` for local profiles (524K strict ceiling) and return explicit error when `review` / `qwen4-review` is unconfigured (never silent fallback, per `AGENTS.md`).
   - Add `stream_options.include_usage` final SSE usage chunk and non-stream `usage` object in `agent/app.py` (`v1_chat`).
3. **`T-4.1` Structured Turn Observability, W3C `traceparent` & `>3%` Regression Alert (`Phase 4`):**
   - Propagate W3C `traceparent` across `web/src/lib/api.ts` -> `proxy.ts` -> `agent/app.py` -> `agent/core.py` -> `seppia`/MCP; add `trace_id`, `ttft_ms`, `decode_tok_s` columns to `turns`.
   - Emit secret-redacted JSONL turn spans (`MIYORI_TURN_LOG`) + optional background `MIYORI_OTLP_ENDPOINT` exporter.
   - Add `miyori_direct_decode_regression_pct` and `miyori_direct_regression_alert` (`>3%`) to `agent/telemetry.py`, surface alert in `TelemetryView.tsx`, and add `config/grafana/miyori-observability.json`.
4. **`T-5.1` Outbound Device Agent (`Phase 5`):**
   - **Important constraint:** `~/miyori-repo/.venv` on `hardpro-llm` does NOT have `websockets` or `wsproto` installed (`NO_WS`).
   - Implement `agent/devices.py` + `bin/miyori-device.py` over **HTTP long-polling** using existing `httpx` (`POST /api/devices/pair`, `GET /api/devices/poll`, `POST /api/devices/reply/{req_id}`) with zero extra dependencies, zero inbound device ports, SHA-256 per-device tokens, capability manifest, and path-sandboxed file/shell relay.
5. **`Phase 7` Line/Page Citations & `Phase 10` Multi-Variant Media:**
   - **Important constraint:** `ctx_fts` (`agent/ctx_index.py`) is an SQLite `fts5` virtual table (`ALTER TABLE` is unsupported). Store `line_start`, `line_end`, `page` in a sibling table `ctx_chunk_meta(source_id, chunk_idx, ...)` and format `"<label>:L<start>-L<end>"` citations in `ctx_search`; add `category` column to `memories`.
   - Add `variants: int = 1..4` (`seed + i`) support to `comfy_srv.py` (`gen_image`), `MediaGenIn` (`/api/media/generate`), and `CreateStudioView.tsx`.
6. **Maintainer Host Ops (operator-only on `hardpro-llm`):**
   - `O-1`: Rotate external SSH-MCP & `gpustack` bootstrap credentials.
   - `O-2`: Confirm/lock `ufw` rules for `8003`/`8095`/`8013`.
   - `T-1.2` tail: Physical server reboot verification during a maintenance window.

## Two Machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on; see `DEVELOPMENT.md` ("Two machines"). Always run `compileall`, `pytest -q`, and `tsc` / `next build` on `hardpro-llm`, and keep `GPU 1` (`4 MiB`), `:8003`, `:8180`, `:8765..8767`, `:9090`, and reverse SSH tunnels untouched.
