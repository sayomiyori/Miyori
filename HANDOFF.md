# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-15**, Windows bench (`E:\Work\Miyori`, `sayomiyori/Miyori` branch `main`, verified through `33e8301`) + live `hardpro-llm` post-reboot verification.

## Current Verified State (Where We Stopped)

### Windows Bench (`E:\Work\Miyori`, Python 3.14.8)
- `.\.venv\Scripts\python.exe -m pytest -q` -> **`213 passed, 4 skipped`**
- `.\.venv\Scripts\python.exe -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp` -> **exit `0`**
- `cd web && npx tsc --noEmit --incremental false && npm run build` -> **exit `0`**
- Chromium Browser QA -> **PASS (`0` console errors)** across Settings (`Review` model & MCP Health), `MemoryView`, `CreateStudioView`, and `TelemetryView`

### Live Rig (`hardpro-llm`, Python 3.12.3, `~/miyori-repo/.venv`, booted `2026-12-15 11:00:49`)
- `pytest -q` -> **`215 passed, 2 skipped`**, `compileall` -> **exit `0`**, `web/` built (`npm run build`)
- `config/mcp`: `miyori-mcp-comfy` rebuilt (`variants: 1..4`) and all 6 `miyori-mcp-*` containers `Up` (`5/5` `probe_ok=True`)
- Live verifications: OTLP `/v1/traces` + `MIYORI_TURN_LOG` (`0600`) + `MIYORI_BASELINE_DECODE_TPS=440` (`33e8301`), `review_model=qwen4-35b-a3b` + `ask_model("review")`, `GPU 2` `flux2-klein` `variants=2` (`2.28 s`) & `member` `minimax-h3` (`12.57 s`), cross-machine LAN `bin/miyori-device.py` (`Windows <-> rig` `read_file`/`write_file`), `O-1`, `O-2`, and physical reboot auto-recovery (`:8003/:8180/:9444/:9443/:8080/:8775/:18935` all `200`)
- **GPU isolation:** `GPU 0` `20,225 MiB` (`seppia :8003`), **`GPU 1` untouched at `4 MiB`**, `GPU 2` `17,014 MiB` (`media_router :8180`)

## Not Verified Yet

1. **SpaceWeb reverse tunnels (`hardpro-mobile-webui`, `hardpro-ai-control-link`, `hardpro-stage-link`)** after the ungraceful power-cycle: still in `activating` auto-restart until stale remote forward sockets on `195.208.123.14` time out (or are cleared on SpaceWeb). (`hardpro-onec-link` is `active`.)

## Ordered Backlog Blueprint (Continue From Here)

Execute one bounded slice at a time with tests + adversarial checks:

1. ~~**Live UI Smoke + `O-3` Obscura Digest Pin:**~~ (**done 2026-12-15**) — `config/mcp/docker-compose.yml` pinned to `h4ckf0r0day/obscura@sha256:75d13c945fd13596575cc26ac256944650834d7dea343a1a0b4f94d2098afe0d`, rig `/agent/api/mcp/status?probe=1` + `:8180` + Playwright Chromium QA passed (`0` console errors).
2. ~~**`T-3.6` Review Lane (`ask_model` + `agent/providers.py`) & Rough Edge `#4` (`/v1/chat/completions` `include_usage`):**~~ (**done 2026-12-15**) — `ask_model` routes `review` / `qwen4-review` / `api:...` through `providers.py` (`review_model` + admin `POST /api/providers/review` + Settings selector), checks `assert_fits` 524K, returns explicit error if unconfigured; `v1_chat` emits non-stream `usage` and SSE `stream_options.include_usage`.
3. ~~**`T-4.1` Structured Turn Observability, W3C `traceparent` & `>3%` Regression Alert (`Phase 4`):**~~ (**done 2026-12-15**) — `agent/observability.py`, `traceparent` propagation end-to-end, `turns` metrics columns, `MIYORI_TURN_LOG`/`MIYORI_OTLP_ENDPOINT`, `>3%` decode regression metrics + UI alert, and `config/grafana/miyori-observability.json`.
4. ~~**`T-5.1` Outbound Device Agent (`Phase 5`):**~~ (**done 2026-12-15**) — `agent/devices.py` + `bin/miyori-device.py` over `httpx` long-polling (`POST /api/devices/pair/start`, `POST /api/devices/pair`, `GET /api/devices/poll`, `POST /api/devices/reply/{req_id}`), SHA-256 tokens, strict `--root` sandbox, and `device_exec`.
5. ~~**`Phase 7` Line/Page Citations & `Phase 10` Multi-Variant Media:**~~ (**done 2026-12-15**) — sibling `ctx_chunk_meta` (`line_start`/`line_end`/`page` citations in `ctx_search`), `memories.category` (`store.py`, `app.py`, `MemoryView.tsx`), and `variants: 1..4` (`seed + i`) in `comfy_srv.py`, `MediaGenIn`, and `CreateStudioView.tsx`.
6. ~~**Maintainer Host Ops (operator-only on `hardpro-llm`):**~~ (**done 2026-12-15**)
   - ~~`O-1`~~: SSH password login verified rejected; `hardpro-gpustack-pilot` rotated (`server.env` mode `0600`, old login `401`, new login `200`).
   - ~~`O-2`~~: `ufw` `8003/8013/8095` on `eno1` restricted to `192.168.88.206` + WireGuard `10.161.47.0/28`.
   - ~~`T-1.2` tail~~: Physical server reboot (`2026-12-15 11:00:49`) auto-recovery verified across systemd, Docker, GPU 0/1/2, and HTTP/MCP probes.

## Two Machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on; see `DEVELOPMENT.md` ("Two machines"). Always run `compileall`, `pytest -q`, and `tsc` / `next build` on `hardpro-llm`, and keep `GPU 1` (`4 MiB`), `:8003`, `:8180`, `:8765..8767`, `:9090`, and reverse SSH tunnels untouched.
