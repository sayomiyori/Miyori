# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-16**, Windows bench (`E:\Work\Miyori`, `sayomiyori/Miyori` branch `main` including **Phase 8 `T-8.1`**, PDF/media fixes, **Phase 9 `T-9.1` Voice**, **`U-1` Temporal + systemd worker**, **`U-2` gVisor/ToolHive MCP Isolation**, **`U-3` Qdrant**, and **`U-4` Langfuse**).

## Current Verified State (Where We Stopped)

### Windows Bench (`E:\Work\Miyori`, Python 3.14.8)
- `.\.venv\Scripts\python.exe -m pytest -q` -> **`265 passed, 4 skipped`** (full suite green on final tree including `tests/test_u2_mcp_sandbox_and_worker_unit.py`)
- `.\.venv\Scripts\python.exe -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp config/retrieval` -> **exit `0`**
- `cd web && npx.cmd tsc --noEmit --incremental false && npm.cmd run build` -> **exit `0`** (`Route /`: `461 kB`, `First Load JS 576 kB`)
- **`T-6.5` Browser Visual QA (`2026-12-16`):**
  - Unauthenticated `LoginView` on live rig (`http://192.168.88.202:8775/`): **PASS** on Desktop (`1366x860`) and Mobile (`375x812`) — full-viewport `MorphOrb` canvas, `0` horizontal overflow, `0` console/page errors.
  - Authenticated workspace on local `next start` (`http://127.0.0.1:18080/` -> throwaway `agent` `:19444`): **PASS** on Desktop (`1366x860`: empty hero `MorphOrb`, `GlobalHoloSidebarCard`, composer submit + bottom dock transition, Zen Mode toggle, Settings + Rudex `Hardcore Dev` theme switch, `Медиа-студия`/`Память`/`Модели и GPU`/`Мониторинг`/`Чат` views) and Mobile (`375x812`: simplified header, no floating `TelemetryHud` overlap, clean composer), with `0` horizontal overflow and `0` uncaught JS/console/page errors. *(Note: when `TelemetryHud` is docked inside the `272px` sidebar and `Недавние чаты (24)` is expanded above it, the recent-chats viewport above the HUD is tight until scrolled/collapsed.)*
  - Live authenticated UI on `http://192.168.88.202:8775/` with `seppia`/MCP and physical smartphone touch-gestures: **PASS** (confirmed by maintainer `2026-12-16`).

### Live Rig (`hardpro-llm` / `192.168.88.202`, verified `2026-12-16`)
- `~/miyori-repo` synced on `main` at **`60bee2f`** (clean tree aside from untracked `config/mcp/data/comfy`), `web/.next/BUILD_ID` built (`2026-12-15 18:36 UTC`), `miyori-agent` & `miyori-web` restarted (`2026-12-15 18:37 UTC`).
- `.venv/bin/python -m pytest -q` -> **`242 passed, 2 skipped`** (`37.66s`)
- `.venv/bin/python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp` -> **exit `0`**
- `systemd --user`: `miyori-{agent,hub,web,gateway}` all **`active (running)`**.
- HTTP: `:9444/healthz`, `:9443/healthz`, `:8080/`, `:8775/`, `:8003/v1/models` (`seppia v0.6.4`), `:8180/health` — all `200 OK`.
- Docker: 6/6 `miyori-mcp-*` containers running with **`ReadonlyRootfs=true`** (`ro=true`) and clean runtime logs; `miyori-jaeger`, `miyori-prometheus`, `miyori-grafana`, `hardpro-gpustack-pilot` all `Up`.
- **GPU isolation:** `GPU 0` `20,515 / 24,576 MiB`, **`GPU 1` untouched at `4 / 24,576 MiB`**, `GPU 2` `18,868 / 24,576 MiB`.

## Not Verified Yet

1. **Remaining deferred heavy upgrade:** tracked in `TASK-QUEUE.md` ("Open Phases & Deferred Complex Upgrades") — **`U-5`** (Multi-stream `vLLM` evaluation on `GPU 0`, opt-in so `seppia` default decode speed is preserved).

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
11. **Next:** Optional **`U-5`** (`vLLM` multi-stream serving benchmark/profile on `GPU 0`) when concurrent multi-user load demands it.

## Two Machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on; see `DEVELOPMENT.md` ("Two machines"). Always run `compileall`, `pytest -q`, and `tsc` / `next build` on `hardpro-llm`, and keep `GPU 1` (`4 MiB`), `:8003`, `:8180`, `:8765..8767`, `:9090`, and reverse SSH tunnels untouched.
