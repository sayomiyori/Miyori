# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-16**, Windows bench (`E:\Work\Miyori`, `sayomiyori/Miyori` branch `main` including **Phase 8 `T-8.1`** Document Intelligence & OCR).

## Current Verified State (Where We Stopped)

### Windows Bench (`E:\Work\Miyori`, Python 3.14.8)
- `.\.venv\Scripts\python.exe -m pytest -q` -> **`248 passed, 4 skipped`** (includes `tests/test_doc_ingest_phase8.py` 300-page scan citation & `docs_srv.py` tests, plus restored `tests/test_office_preview.py` tests)
- `.\.venv\Scripts\python.exe -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp` -> **exit `0`**
- `cd web && npx.cmd tsc --noEmit --incremental false && npm.cmd run build` -> **exit `0`** (`Route /`: `460 kB`, `First Load JS 575 kB`; full-stage `920`-particle `MorphOrb`, `660ms` FLIP composer docking, full-page `LoginView` orb, `GlobalHoloSidebarCard`, created file cards + `ArtifactDrawer` navigation, mobile header/HUD fixes)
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

1. **Remaining open phase & deferred heavy upgrades:** tracked in `TASK-QUEUE.md` ("Open Phases & Deferred Complex Upgrades") — **Phase 9 (`T-9.1` Voice)** and **`U-1..U-5`** (`Temporal`, `ToolHive`/microVM, `Qdrant` + local embed/rerank, `Langfuse`, `vLLM`).

## Ordered Backlog Blueprint (Continue From Here)

1. ~~**`ADR-0011` Lean Closures for Phases 2, 3, 6, 7 & SVG/Doc Sync**~~ (**done 2026-12-15**)
2. ~~**`T-6.5` Full-Stage 3D Hologram Companion + Merged Rig Fixes**~~ (**done 2026-12-15**, QA verified **2026-12-16**)
3. ~~**Rig sync, hardened MCP runtime, Linux `pytest` & `E:\Work\Miyori` sync**~~ (**done 2026-12-16**)
4. ~~**Phase 8 (`T-8.1` Document Intelligence & OCR)**~~ (**done 2026-12-16**) — `agent/doc_ingest.py`, `doc_ingest` tool + `ctx_index` rich-doc routing, `POST /api/docs/ingest`, `docs_srv.py` `doc_parse`/`doc_ocr`, 300-page scan citation exit criterion verified.
5. **Next:** Pick the next sprint from `TASK-QUEUE.md`: **Phase 9 (`T-9.1` Voice)** or **`U-1..U-5`**.

## Two Machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on; see `DEVELOPMENT.md` ("Two machines"). Always run `compileall`, `pytest -q`, and `tsc` / `next build` on `hardpro-llm`, and keep `GPU 1` (`4 MiB`), `:8003`, `:8180`, `:8765..8767`, `:9090`, and reverse SSH tunnels untouched.
