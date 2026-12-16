# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-16**, Windows bench (`E:\Work\Miyori`, `sayomiyori/Miyori` branch `main` including **Phase 8 `T-8.1`**, PDF/media fixes, **Phase 9 `T-9.1` Voice**, **`U-1` Temporal + systemd worker**, **`U-2` gVisor `runsc`/`runsc-host` + ToolHive `thv run`**, **`U-3` Qdrant**, **`U-4` Langfuse**, **`U-5` vLLM multi-stream**, and **`T-6.6` account/per-model system prompts + inline workspace images + Skills/Plugins/MCP library import**).

## Current Verified State (Where We Stopped)

### Windows Bench (`E:\Work\Miyori`, Python 3.14.8)
- `.\.venv\Scripts\python.exe -m pytest -q` -> **`274 passed, 4 skipped`** (full suite green including `tests/test_u2_mcp_sandbox_and_worker_unit.py`, `tests/test_u5_vllm_multistream.py`, `tests/test_prompts_and_library_t66.py`, and `tests/test_onec_reader_mcp.py` with loopback OData HTTP test)
- `.\.venv\Scripts\python.exe -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp config/retrieval tests` -> **exit `0`**
- `cd web && npx.cmd tsc --noEmit --incremental false && npm.cmd run build` -> **exit `0`** (`Route /`: `464 kB`, `First Load JS 578 kB`)
- **`T-6.5` Browser Visual QA (`2026-12-16`):**
  - Unauthenticated `LoginView` on live rig (`http://192.168.88.202:8775/`): **PASS** on Desktop (`1366x860`) and Mobile (`375x812`) — full-viewport `MorphOrb` canvas, `0` horizontal overflow, `0` console/page errors.
  - Authenticated workspace on local `next start` (`http://127.0.0.1:18080/` -> throwaway `agent` `:19444`): **PASS** on Desktop (`1366x860`: empty hero `MorphOrb`, `GlobalHoloSidebarCard`, composer submit + bottom dock transition, Zen Mode toggle, Settings + Rudex `Hardcore Dev` theme switch, `Медиа-студия`/`Память`/`Модели и GPU`/`Мониторинг`/`Чат` views) and Mobile (`375x812`: simplified header, no floating `TelemetryHud` overlap, clean composer), with `0` horizontal overflow and `0` uncaught JS/console/page errors. *(Note: when `TelemetryHud` is docked inside the `272px` sidebar and `Недавние чаты (24)` is expanded above it, the recent-chats viewport above the HUD is tight until scrolled/collapsed.)*
  - Live authenticated UI on `http://192.168.88.202:8775/` with `seppia`/MCP and physical smartphone touch-gestures: **PASS** (confirmed by maintainer `2026-12-16`).

### Live Rig (`hardpro-llm` / `192.168.88.202`, verified `2026-12-16`)
- `~/miyori-repo` synced on `main`; `.venv/bin/python -m pytest -q` -> **`276 passed, 2 skipped`** (`44.50s`)
- `.venv/bin/python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp config/retrieval tests` -> **exit `0`**
- `cd ~/miyori-repo/web && npx tsc --noEmit --incremental false && npm run build` -> **exit `0`** (`Route /: 464 kB`)
- **`T-3.8` Live 1C:Retail (`hardpro-onec-reader` mTLS `:18771`, `2026-12-16`):** `miyori-mcp-onec` rebuilt under `runsc-host` (`Readonly=true`, `Network=host`), mounting `:ro` certs & snapshots; `GET /api/mcp/status?probe=1` -> `6/6` `probe_ok=True` (`onec` `10` tools); direct `onec_status` (`live_1c_connected=True`, `22,588` variants), `onec_search`, `onec_report`, live `onec_order("0000-000550", "2026")` (`7,850 ₽`), live mTLS `reader://odata` (`onec_entities` `6` EntitySets, `onec_query("Catalog_Склады")` -> `Севастополь`/`Симферополь`, `Catalog_Номенклатура`, `onec_get("Catalog_Номенклатура", "00-00000004")`, `Document_ЗаказПокупателя`), and live `team` chat turns verified.
- **External `https://studio.hard-pro.ru/` E2E & Browser QA (`2026-12-16`):** Unauthenticated Browser QA confirmed clean `LoginView` (`HTTP 200`, `MorphOrb` `<canvas>` `1280x800`, `0` console/5xx errors); Authenticated `team` Browser QA via `playwright-core` + Chrome (`1366x860`) clicked Settings (`160` skills/`17` plugins/`20` MCPs visible), executed a live 1C OData + inline workspace image chat turn (`Симферополь`/`Севастополь` + `<img>` loaded `1240x1754` with `0` hidden-image notices, `0` console/JS/5xx errors), and cleaned up the temporary test session.
- `MIYORI_MODELS_FILE=config/miyori/profiles.json .venv/bin/python bin/miyori-model.py check` -> **`ok: true, problems: []`**
- `systemd --user`: `miyori-{agent,hub,web,gateway,temporal-worker}` all **`active (running)`**.
- HTTP: `:9444/healthz`, `:9443/healthz`, `:8080/`, `:8775/`, `:8003/v1/models` (`seppia v0.6.4`), `:8180/health`, `/api/mcp/sandbox` (`gvisor_runsc: true`, `gvisor_runsc_host: true`, `toolhive_thv: true`) — all `200 OK`; `6/6` MCP `probe_ok=True`.
- Docker: 6/6 `miyori-mcp-*` containers running with **`ReadonlyRootfs=true`** (`ro=true`) under gVisor (`runsc` for `docs`/`onec`/`shell`/`browser`, `runsc-host` for `comfy`/`media`); `miyori-temporal`, `miyori-langfuse`, `miyori-langfuse-db`, `miyori-retrieval`, `miyori-qdrant`, `miyori-jaeger`, `miyori-prometheus`, `miyori-grafana`, `hardpro-gpustack-pilot` all `Up`.
- **Live ToolHive `thv run` (`v0.80.0`):** verified external `python:3.12-slim` OCI container via `McpServer(sandbox="toolhive")` (`initialize`, `health_probe`, `call("sandbox_uname")`, `thv list`, and `thv rm` on `stop()`).
- **Live `U-5` `vLLM` benchmark (`benchmarks/0.2/u5-vllm-multistream.md`):** `qwen3.5-9b-vllm` (`:8043`, 262K, `20,117 MiB` VRAM, `45.22s` cold boot) scaled to `649.7 tok/s` `@8` (`0` errors, `130.4 ms` max TTFT) vs `seppia` `573.89 tok/s` (`3/8` `503` errors); `seppia :8003` restored automatically via `miyori-model.py start qwen4-35b-a3b`.
- **GPU isolation:** `GPU 0` `20,225 / 24,576 MiB`, **`GPU 1` untouched at `4 / 24,576 MiB`**, `GPU 2` `18,868 / 24,576 MiB`.

## Not Verified Yet

None — Phases 0–10 and deferred upgrades `U-1` through `U-5` are implemented, built (`pytest` + `compileall` + `web` `tsc`/`next build`), and verified live on `hardpro-llm`.

## Ordered Backlog Blueprint (Continue From Here)

1. ~~**`ADR-0011` Lean Closures for Phases 2, 3, 6, 7 & SVG/Doc Sync**~~ (**done 2026-12-15**)
2. ~~**`T-6.5` Full-Stage 3D Hologram Companion + Merged Rig Fixes**~~ (**done 2026-12-15**, QA verified **2026-12-16**)
3. ~~**Rig sync, hardened MCP runtime, Linux `pytest` & `E:\Work\Miyori` sync**~~ (**done 2026-12-16**)
4. ~~**Phase 8 (`T-8.1` Document Intelligence & OCR)**~~ (**done 2026-12-16**)
5. ~~**PDF inline preview, workspace inline media & anti-refusal prompt fixes**~~ (**done 2026-12-16**)
6. ~~**Phase 9 (`T-9.1` Real-time Voice & Audio)**~~ (**done 2026-12-16**)
7. ~~**`U-3` Dedicated Qdrant + Local CPU Embed/Rerank Stack + `miyori-reindex.py`**~~ (**done 2026-12-16**)
8. ~~**`U-4` Langfuse Prompt & Eval Stack (`config/langfuse/`)**~~ (**done 2026-12-16**)
9. ~~**`U-1` Temporal Server (`config/temporal/` + `miyori-temporal-worker.service`)**~~ (**done 2026-12-16**)
10. ~~**`U-2` gVisor (`runsc`) / ToolHive MCP Isolation**~~ (**done 2026-12-16**)
11. ~~**`U-5` Multi-stream `vLLM` benchmark/profile on `GPU 0`**~~ (**done 2026-12-16**)
12. ~~**`T-6.6` Account/Per-Model System Prompts, Inline Workspace Images & Library Import on `studio.hard-pro.ru`**~~ (**done 2026-12-16**)
13. ~~**`T-3.8` Live 1C:Retail (`hardpro-onec-reader` mTLS `:18771`) MCP Bridge on `studio.hard-pro.ru`**~~ (**done 2026-12-16**)

## Two Machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on; see `DEVELOPMENT.md` ("Two machines"). Always run `compileall`, `pytest -q`, and `tsc` / `next build` on `hardpro-llm`, and keep `GPU 1` (`4 MiB`), `:8003`, `:8180`, `:8765..8767`, `:9090`, and reverse SSH tunnels untouched.
