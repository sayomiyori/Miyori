# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-15**, Windows bench (`D:\Programming\Miyori`, `sayomiyori/Miyori` branch `main`, including `ADR-0011` Phase 2/3/6/7 closures, SVG/doc sync, merged live rig fixes, and `T-6.5` full-stage 3D Hologram UI).

## Current Verified State (Where We Stopped)

### Windows Bench (`D:\Programming\Miyori`, Python 3.14.0)
- `.\.venv\Scripts\python.exe -m pytest -q` -> **`240 passed, 4 skipped`** (39 test files; includes `test_workflows_phase2.py`, `test_phase3_sandbox_and_skills_git.py`, `test_mcp_widgets_phase6.py`, `test_memory_phase7.py`)
- `.\.venv\Scripts\python.exe -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp` -> **exit `0`**
- `cd web && npx tsc --noEmit --incremental false && npm run build` -> **exit `0`** (`Route /`: `460 kB`, `First Load JS 575 kB`; full-stage `920`-particle `MorphOrb`, `660ms` FLIP composer docking, full-page `LoginView` orb, `GlobalHoloSidebarCard`, created file cards + `ArtifactDrawer` navigation, mobile header/HUD fixes)
- All SVGs under `assets/` verified valid XML; benchmarks in `README*`, `hero-banner.svg`, `badge-decode.svg`, `badge-tests.svg`, and `chart-single-gpu-engines.svg` aligned with `qwen4-35b-a3b-lab` & `rtx3090-videogen-lab`.

### Live Rig (`hardpro-llm-remote` / `10.161.47.1`, read-only SSH check `2026-12-15`)
- `~/miyori-repo` at `7f5849b` with **8 local uncommitted files** (`+568/-197` in `agent/app.py`, `agent/core.py`, `web/src/app/layout.tsx`, `AppShell.tsx`, `ArtifactDrawer.tsx`, `ChatView.tsx`, `HoloProgressBar.tsx`, `MarkdownView.tsx`: UTF-8 download filenames, admin workspace fix, chat file cards opening in `ArtifactDrawer`, `aria-label` polish) + untracked `config/mcp/data/`. Preserved untouched.
- `systemd --user`: `miyori-{agent,hub,web,gateway}` + `miyori-spaceweb-link` + protected `hardpro-*` units all `active running`.
- HTTP (10/10 `200 OK`): `:9444/healthz`, `:9443/healthz`, `:8080/`, `:8775/agent/healthz`, `:8775/grafana/api/health`, `:8180/health` (`daily`), `:8003/v1/models` (`seppia v0.6.4`), `:9091/-/healthy`, `:3001/api/health`, `:16686/`.
- Docker (10/10 `Up`): 6 `miyori-mcp-*` containers, `miyori-prometheus`, `miyori-grafana`, `miyori-jaeger`, `hardpro-gpustack-pilot`.
- **GPU isolation:** `GPU 0` `20,515 MiB` (`seppia v0.6.4`), **`GPU 1` untouched at `4 MiB`**, `GPU 2` `18,744 MiB` (`media_router :8180`).
- *(Last full Linux pytest run was `215 passed, 2 skipped` at `15b61b5` before `e414241`/`7f5849b`/today's changes.)*

## Not Verified Yet

1. **Rig sync & Linux test/rebuild** for today's commits (`e414241`, `7f5849b`, and `ADR-0011` Phase 2/3/6/7 closures), reconciling the 8 uncommitted live edits on `hardpro-llm` first.
2. **Docker compose runtime restart** of `config/mcp/docker-compose.yml` on `hardpro-llm` with the new `read_only: true` / `cap_drop: ALL` / `no-new-privileges` / `tmpfs` hardening.
3. **Live browser visual QA (`T-6.5`)** across desktop and mobile (`375px`) viewports (all tabs, Zen Mode, composer, empty chat hero, login screen, touch drag/tap & Rudex themes).
4. **Remaining open phases & deferred heavy upgrades:** tracked in `TASK-QUEUE.md` ("Open Phases & Deferred Complex Upgrades") — **Phase 8 (`T-8.1`)**, **Phase 9 (`T-9.1`)**, and **`U-1..U-5`** (Temporal, ToolHive/microVM, Qdrant+local embed/rerank, Langfuse, `vLLM`).

## Ordered Backlog Blueprint (Continue From Here)

1. ~~**Live UI Smoke + `O-3` Obscura Digest Pin**~~ (**done 2026-12-15**)
2. ~~**`T-3.6` Review Lane & `#4` `/v1/chat/completions` `include_usage`**~~ (**done 2026-12-15**)
3. ~~**`T-4.1` W3C `traceparent`, OTLP/Jaeger/Grafana & `>3%` Alert**~~ (**done 2026-12-15**)
4. ~~**`T-5.1` Outbound HTTP Long-Poll Device Agent**~~ (**done 2026-12-15**)
5. ~~**`Phase 10` Multi-Variant Media (`variants: 1..4`) & `Phase 7` Citations/Categories**~~ (**done 2026-12-15**)
6. ~~**Maintainer Host Ops (`O-1`, `O-2`, `O-3`, `T-1.2` physical reboot, SpaceWeb tunnels)**~~ (**done 2026-12-15**)
7. ~~**`ADR-0011` Lean Closures for Phases 2, 3, 6, 7 & SVG/Doc Sync**~~ (**done 2026-12-15**) — `agent/workflows.py` + `BoundedSubagentPool`, hardened `config/mcp/docker-compose.yml` + git/subtree `agent/skills.py` + `bin/miyori-skills.py`, `McpWidgetRenderer.tsx`, hybrid `ctx_chunk_vec` + `agent/memory_graph.py`.
8. ~~**`T-6.5` Full-Stage 3D Hologram Companion + Merged Rig Fixes**~~ (**done 2026-12-15**) — `920`-particle `fullStage` `MorphOrb`, `660ms` FLIP composer flight, `LoginView` full-page background orb, `GlobalHoloSidebarCard`, plus merged rig UTF-8 downloads, admin workspace access, created file cards, and mobile header/HUD layout.
9. **Next:** Reconcile stash on `hardpro-llm`, pull `main`, rebuild `web/` & hardened `config/mcp` containers, run Linux `pytest -q` and restart `miyori-agent` + `miyori-web`.
10. **Open Phases & Deferred Complex Upgrades:** Execute **Phase 8 (`T-8.1` Documents/OCR)**, **Phase 9 (`T-9.1` Voice)**, and heavy scale-up items **`U-1..U-5`** (`Temporal`, `ToolHive`/microVM, local `embed/rerank` + `Qdrant`, `Langfuse`, `vLLM`) from `TASK-QUEUE.md` in dedicated sprints.

## Two Machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on; see `DEVELOPMENT.md` ("Two machines"). Always run `compileall`, `pytest -q`, and `tsc` / `next build` on `hardpro-llm`, and keep `GPU 1` (`4 MiB`), `:8003`, `:8180`, `:8765..8767`, `:9090`, and reverse SSH tunnels untouched.
