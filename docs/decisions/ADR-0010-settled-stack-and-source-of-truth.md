# ADR-0010 — Settled Stack, Single Source of Truth, and Legacy Cutover Boundary

- Date: 2026-12-13
- Status: accepted
- Supersedes: UI and immediate loop-replacement clauses of `ADR-0008` (AI SDK 7.1 frontend and immediate PydanticAI rewrite), remaining LibreChat-as-only-UI text in `ADR-0005` / `docs/00..07`, and `D15`
- Refines: `D17` (distinguishes the protected legacy `hardpro-*` CPU production contour from services migrating to `miyori-*` units)
- Keeps: `ADR-0001`, `ADR-0002` (512K context default), `ADR-0003` (no proxy on direct path), `ADR-0006` (one model id), `ADR-0009` (Streamable-HTTP MCP, `GPU 0` native Vision, `GPU 1` exclusion), and future-phase targets from `ADR-0008` (Temporal durable workflows, ToolHive isolation, OTel/Grafana/Langfuse, multi-device gateway, MinerU/PaddleOCR, Voice)

## Context

Between 2026-12-09 and 2026-12-12, three independent documentation threads diverged:

1. Pre-repo discovery notes (Dec 9–11) lived in a local scratch git repo with conflicting `ADR-0001..0006` numbering, while `sayomiyori/Miyori` became the public product repository.
2. On 2026-12-11, `ADR-0005` declared LibreChat as the only UI and `ADR-0008` proposed replacing the entire runtime and UI with PydanticAI + Temporal + OpenClaw + Next.js/AI SDK 7.1, leaving `ARCHITECTURE.md` and `docs/00..07` contradicting each other.
3. On 2026-12-12, the shipped sprint (`T-1.9`, `T-6.1`, `T-6.2`, `T-6.3`) established the working production stack in code: Next.js 15 + `@assistant-ui/react` PWA (`web/`), Miyori's FastAPI agent loop (`agent/`), multi-user PBKDF2/cookie isolation, SQLite FTS5 BM25 Context Vault (`agent/ctx_index.py`), external API orchestrator (`agent/providers.py`), live telemetry + Prometheus (`/metrics` via `agent/telemetry.py`), Streamable-HTTP MCP (`Obscura --slim` + 5 FastMCP sidecars on `127.0.0.1`), and strict `3× RTX 3090` isolation (`ADR-0009`).
4. A read-only audit on `hardpro-llm` (2026-12-13) confirmed `~/miyori-repo` is synced at `3dc5c6e` (`156 passed, 2 skipped` on Python 3.12.3, `web/.next` built) and all 6 `miyori-mcp-*` containers (`127.0.0.1:9100..9105`) are running. `seppia --vision` defaults to `auto` and already serves live Vision on `GPU 0` (`+0 MiB` permanent VRAM), while `agent`/`hub`/`gateway` still run out of `~/hardpro` under legacy `hardpro-*.service` units alongside the protected CPU production contour (1C catalog, storefront widget, reverse SSH tunnels, including `hardpro-openwebui :8765` for SpaceWeb) and `GPU 2` `ComfyUI`; `Strata` (`:8095`) holds `21.7 GiB` on `GPU 2` alongside idle `ComfyUI`, and live browser QA of `3dc5c6e` (`MermaidBlock` theme-switch SVG cache) remains open in `T-1.11`.

## Decision

1. **Single source of truth.**
   - `sayomiyori/Miyori` is the canonical source of truth for Miyori code, architecture, ADRs, roadmap, task queue, and verification status.
   - `hardpro-llm` holds live runtime state, systemd units, secrets (`*.env`, `agent/mcp.json`), weights, and actual GPU/port bindings.
   - Sibling lab repositories (`sayomiyori/qwen4-35b-a3b-lab`, `sayomiyori/rtx3090-videogen-lab`, and historical `sayomiyori/3x3090-ai-lab`) own hardware/model benchmarks and are linked rather than duplicated.
   - External local discovery/scratch workspaces (such as Dec 9–11 planning trees) are historical archives only and never an authoritative second tree.

2. **Settled current stack (Dec 12–13 canon).**
   - **Frontend:** Miyori Studio PWA (`web/`, Next.js 15 + `@assistant-ui/react@0.15.40`, RU/EN localization, Settings Center & Rudex Studio, Recharts/Mermaid visuals, Seppia Telemetry HUD, Projects preview/ZIP). `agent/ui.html` remains the zero-build fallback. `config/librechat/` is retained solely as an optional/historical OpenAI-compatible client template.
   - **Core & Orchestration:** Miyori's FastAPI daemon (`agent/app.py`, `agent/core.py`, `agent/tools.py`, `agent/mcp.py`, `agent/store.py`, `agent/security.py`, `agent/providers.py`, `agent/ctx_index.py`, `agent/telemetry.py`, `agent/skills.py`), `models/registry.py`, `hub/app.py`, `gateway/gateway.py`, and optional `traceproxy/`.
   - **Context & Memory:** Strict 524,288-token (`512K`) ceiling (`assert_fits`) paired with opt-outable two-tier non-silent compaction (`0.85` threshold), lossless FTS5 BM25 Context Vault (`agent/ctx_index.py`), and per-user durable `memories`.
   - **MCP & Hardware Topology:** Persistent `Streamable-HTTP` (`Obscura --slim :9100` + 5 FastMCP sidecars `:9101..9105` on `127.0.0.1`) + `stdio` fallback. `GPU 0` = `seppia` 512K (`Qwen4-35B-A3B`) + Host-RAM `--vision`; `GPU 1` = excluded/untouched by Miyori; `GPU 2` = `ComfyUI` (`:8188`).

3. **Future-phase scope retained from `ADR-0008`.**
   - `Temporal` (durable turns / cancellation, Phase 2), `ToolHive` + hardened `FastMCP` isolation (Phase 3), `OTel` + `Grafana` + `Langfuse` atop `agent/telemetry.py` (Phase 4), `OpenClaw`/outbound device gateway (Phase 5), and `MinerU` / `PaddleOCR` / `Voice` (later phases) remain target additions layered onto the settled core when their phase gates open — not wholesale rewrites of `agent/core.py` or `web/`.

4. **Legacy `hardpro-*` cutover boundary (`D17` refinement).**
   - Protected CPU production services (`hardpro-catalog`, `hardpro-widget`, `hardpro-onec-link`, `hardpro-stage-link`, `hardpro-ai-control`, `hardpro-ai-control-link`, `hardpro-flowise`) and `GPU 2` (`hardpro-3d-factory` / ComfyUI) remain live and undisturbed on `hardpro-llm`.
   - `T-1.2` migrates `agent`, `hub`, `gateway`, and `web/` onto `miyori-*` systemd units from `examples/systemd/` (`miyori-agent.service`, `miyori-hub.service`, `miyori-web.service`, `miyori-gateway.service`) without touching the protected CPU contour or `GPU 1`.

## Alternatives

- **Keep LibreChat (`ADR-0005`) and treat `web/` as experimental:** rejected because `web/` already ships full PWA, multi-user isolation, telemetry, Rudex themes, and project tooling verified in `T-6.1`–`T-6.3`.
- **Keep `ADR-0008` as an unamended rewrite mandate:** rejected because leaving it unamended makes `README.md`, `ARCHITECTURE.md`, and `TASK-QUEUE.md` contradict `web/` and `agent/`.

## Consequences

- `docs/00-STACK.md`, `docs/01-WIRING.md`, `docs/03-BEFORE-PUSH.md`, and `docs/07-RIG.md` are explicitly marked historical / partially superseded by `ADR-0009` and `ADR-0010`.
- Scenario C (`LibreChat` UI overhead benchmark) is closed by obsolescence; any future UI latency measurement targets `web/` directly.
- Remaining immediate engineering work narrows to `T-1.2` (rig systemd cutover + `web/` `:8080` deployment after populating `config/miyori/miyori.env` and `agent/mcp.json`, keeping `hardpro-openwebui :8765` undisturbed for SpaceWeb), `T-1.3` (1M live engine check; 512K live parity + 512K/1M platform refusal already verified), `T-1.11` (live browser QA of `3dc5c6e` Mermaid fix, `GPU 2` ComfyUI generation after freeing `Strata`, and evaluating `seppia main cu135` / `SC117`), and maintainer host security hygiene.
