# PROJECT-MAP.md

Single unified map for `sayomiyori/Miyori` — repository layout, cross-repo source-of-truth boundaries, continuous project history, and live `hardpro-llm` topology.

---

## 1. Source-of-Truth Matrix

| Domain | Canonical Home | Owns | Rule |
|---|---|---|---|
| **Product platform & UI** | [`sayomiyori/Miyori`](https://github.com/sayomiyori/Miyori) | Agent loop, Gateway, Hub, Switchboard, Miyori Studio PWA (`web/`), MCP client & sidecar specs, ADRs, roadmap, task queue, state | **Single truth** for Miyori architecture, code, and decisions (`D12`, `ADR-0010`) |
| **Live host & deployment state** | `hardpro-llm` | Running services, systemd units, `*.env`, `agent/mcp.json`, weights, real ports, GPU allocations | Runtime facts come from read-only inspection (`nvidia-smi`, `ss`, `systemctl`, `curl`), never memory |
| **Qwen4 LLM & GPU benchmarks** | [`sayomiyori/qwen4-35b-a3b-lab`](https://github.com/sayomiyori/qwen4-35b-a3b-lab) | 25 stages on `1×`/`2×`/`3× RTX 3090`, `seppia`, `QEngine`, `Strata`, `vLLM`, `llama.cpp`, BAR1 P2P, HumanEval 164, `results.json` | Linked from `Miyori`, never duplicated or forked |
| **Video / image generation bench** | [`sayomiyori/rtx3090-videogen-lab`](https://github.com/sayomiyori/rtx3090-videogen-lab) | `GPU 2` ComfyUI benchmarks (`runs.csv`, 72 runs), upscalers, workflows | Linked from `Miyori` |
| **Historical predecessor (`hardpro`)** | [`sayomiyori/3x3090-ai-lab`](https://github.com/sayomiyori/3x3090-ai-lab) | Pre-extraction `hardpro` history and Stages 16–22 archive | Historical reference only (`D17`, `ADR-0010`) |

> **Anti-drift rule (`ADR-0010`):** Local discovery/scratch trees (such as Dec 9–11 T3 Code / OpenCode working folders) are historical archives. Never maintain a parallel untracked `ADR-*`, `TASK-QUEUE.md`, or `CURRENT-STATE.md` outside `sayomiyori/Miyori`.

---

## 2. Continuous History Map (Nov 2026 – 2026-12-15)

| Date | Milestone | Repo / Commit | What Changed & Verified |
|---|---|---|---|
| **2026-11-20 – 12-06** | Predecessor (`hardpro` / `3x3090-ai-lab`) | `3x3090-ai-lab` (`1939080`) | Built `~/hardpro` (~5.9K LOC Python: agent, hub, gateway, traceproxy, 1C catalog/widget + reverse tunnels) and initial 3× RTX 3090 benchmarks |
| **2026-12-08 – 12-09** | Qwen4 discovery & 512K baseline | `qwen4-35b-a3b-lab` (`16cf657`), `3x3090-ai-lab` (`05b10fb`) | Evaluated `Qwen4-35B-A3B` across `llama.cpp`, `Strata`, `seppia`, `vLLM`, `QEngine`; locked **512K** (`524,288`) as default context (`ADR-0002`); inventoried `~/hardpro` and identified legacy secrets for rotation |
| **2026-12-10 – 12-11** | `Miyori 0.1.0` extraction, security hardening & rig merge | `Miyori` (`e63b84e` → `8a30532` → `bb16cf2`) | Sanitized 55-file extraction; cross-platform PID/zombie fixes (`T-1.4`); `T-1.5` A+B & `T-1.6` MCP transport bench; `D16` CSRF/SSRF/PID-identity hardening; merged rig `config/` & `experiments/`; verified `seppia` 512K (`T-1.8`) and LibreChat → agent → seppia E2E (`T-1.1`); recorded `ADR-0008` target stack |
| **2026-12-12 (Lab)** | Qwen4 25-stage completion & ComfyUI bench | `qwen4-35b-a3b-lab` (`8d16012`), `rtx3090-videogen-lab` (`5e8cd0e`) | Enabled bare-metal PCIe 4.0 BAR1 P2P (`OK` 6/6 pairs); re-measured `QEngine 2.2.0` + `DFlash2` (closed Issue #1); HumanEval 164; `seppia main` `cu135` (`680.0 tok/s` `seal2` 512K); uncensored winner `SC117 UD-IQ4_XS`; 72 ComfyUI runs |
| **2026-12-12 (Miyori)** | Settled stack sprint (`T-1.9`, `T-6.1`–`T-6.3`) | `Miyori` (`9d4135c` → `3dc5c6e`) | `ADR-0009` (`GPU 0` `seppia` + Host-RAM `--vision`, `GPU 1` untouched, `GPU 2` ComfyUI, Streamable-HTTP MCP `Obscura --slim` + 5 FastMCP containers on `127.0.0.1`); post-`T-1.9` `T-1.5` (`−81.3%` tokens, `−65%` cold TTFT); **Miyori Studio PWA** (`web/`, Next.js 15 + `@assistant-ui/react`, RU/EN UI, multi-user PBKDF2/cookie isolation, FTS5 BM25 Context Vault, external API orchestrator, 10-section Settings + Rudex Studio, Recharts/Mermaid, live `seppia` Telemetry HUD + Prometheus) |
| **2026-12-13** | Source-of-truth reconciliation | `Miyori` (`ADR-0010`) | Read-only audit of `hardpro-llm` (`156 passed, 2 skipped` at `3dc5c6e`, `web/.next` built); reconciled `DECISIONS.md`, `CURRENT-STATE.md`, `ARCHITECTURE.md`, `TASK-QUEUE.md`, `ROADMAP.md`, `HANDOFF.md`, `docs/08-STACK-BOM.md`; marked `docs/00..07` historical; aligned remaining cutover & ops backlog |
| **2026-12-13** | Backlog sprint (`T-2.1`..`T-4.2` & Studio GPU 2 UI) | `Miyori` (`328f211` → `0aba1a9` → Slice 4) | Closed `T-2.1`/`T-2.2` durable turns + cancellation (`328f211`, verified live on `hardpro-llm`), `T-3.1` interactive approvals + `ApprovalDialog.tsx` (`e14ee6a`, verified live on `hardpro-llm`), `T-3.2` MCP health/circuit/logs (`0aba1a9`, verified live on `hardpro-llm`), `T-4.2` `bin/miyori-bench.py`, and `CreateStudioView.tsx` GPU 2 Media Router `:8180` controls |
| **2026-12-14** | Full-stack hardening, `T-3.2` UI, `DESIGN.md` & SEO | `Miyori` | Hardened MCP sidecars, `AuthRateLimiter`, member RBAC & media/project isolation, `gateway`/`hub`/`registry`/`traceproxy` fixes, wired `T-3.2` MCP health UI, fixed UI bugs/a11y/unslop + added `DESIGN.md`, passed Adversarial Review + Critic (`204 Win / 206 Linux` tests), updated SVGs & GitHub SEO |
| **2026-12-15** | Phases 1, 2, 3, 4, 5, 6, 7, 10 closed (`ADR-0011`) | `Miyori` (`636a390` → `7f5849b` + local) | Closed `O-1..O-3`, `T-1.2` physical reboot, `T-3.6`, `T-4.1` (OTLP/Prometheus/Grafana/Jaeger + `/grafana`), `T-5.1` outbound Device Agent, `variants: 1..4`, OpenCode/API presets, `e414241` (`reasoning_delta`, `206` video, `HoloProgressBar`), `7f5849b` (`office_preview.py`, Orchestrator/Auto-Review, `BrandProvider`, `ModelPicker`, `systemd_unit`), and `ADR-0011` lean closures (`workflows.py`, hardened MCP compose, git/subtree skills, `McpWidgetRenderer`, hybrid vector+BM25 + `memory_graph.py`) |

---

## 3. Repository Tree (`sayomiyori/Miyori`)

```
Miyori/
├── README.md / README.ru.md   overview, benchmarks, architecture diagram, quick start
├── AGENTS.md                  rules for coding agents working in this repo
├── ARCHITECTURE.md            layers, request paths, GPU & 512K context contracts
├── DESIGN.md                  Miyori Studio design tokens, typography & anti-slop UI contract
├── CURRENT-STATE.md           verified state, live rig snapshot, honest gaps
├── ROADMAP.md                 phases 0–10 and exit criteria
├── PROJECT-MAP.md             this file (source-of-truth matrix, history, tree, ports)
├── DEVELOPMENT.md             setup, two-machine workflow, test & security invariants
├── DECISIONS.md               ADR-0001..0011 + D11..D17 index
├── TASK-QUEUE.md              ordered backlog and open tasks
├── HANDOFF.md                 living session handoff
├── CONTRIBUTING.md            contribution rules
├── SECURITY.md                threat model and reporting
├── LICENSE / NOTICE           Apache-2.0 license and third-party attributions
├── pyproject.toml             package metadata and pytest configuration
├── constraints.txt            pinned Python dependencies
├── agent/
│   ├── app.py                 FastAPI surface: auth, sessions, SSE chat, OpenAI shim, workflows, devices, projects, skills, telemetry
│   ├── core.py                model loop, 512K budget, two-tier compaction, orchestrator/auto-review, MCP bootstrap
│   ├── tools.py               built-in tool belt (shell, files, grep, http_fetch, web_search, models, gpu, skills, ctx_*, memory_graph_*, device_exec)
│   ├── mcp.py                 stdio + persistent Streamable-HTTP (2025-06-18) MCP client + declarative widget validator
│   ├── providers.py           external API providers (openai, anthropic, gemini, openrouter, opencode, etc.) + delegation + review lane
│   ├── ctx_index.py           SQLite FTS5 BM25 + optional vector/reranker RRF Context Vault with page/line citations
│   ├── memory_graph.py        SQLite bi-temporal Knowledge Graph (`kg_entities`, `kg_facts`, `as_of`)
│   ├── workflows.py           SQLite durable workflows & `BoundedSubagentPool`
│   ├── devices.py             outbound HTTP long-poll Device Agent registry & command broker
│   ├── observability.py       W3C `traceparent`, secret-redacted `MIYORI_TURN_LOG`, async OTLP/HTTP exporter
│   ├── office_preview.py      server-side `.pptx`/`.docx`/`.xlsx`/`.csv`/`.zip` preview parser
│   ├── telemetry.py           live seppia / NVML / proc stats + `>3%` regression alert + Prometheus metrics
│   ├── security.py            CSRF/Origin guard + `AuthRateLimiter` + SSRF DNS-pinning transport
│   ├── skills.py              SKILL.md front-matter index, CRUD, and git/subtree versioning
│   ├── store.py               SQLite WAL store (users, turns, sessions, messages, memories, projects, snapshots)
│   ├── status_report.py       read-only host report helper
│   └── ui.html                zero-build dual-theme chat fallback UI
├── web/                       Miyori Studio PWA (Next.js 15 + @assistant-ui/react + Tailwind v4)
│   ├── package.json           Node dependencies (recharts, mermaid, lucide-react, @assistant-ui/react)
│   ├── next.config.ts         Next.js config
│   └── src/
│       ├── app/               App Router pages + /agent, /hub, and /api/manifest routes
│       ├── components/        AppShell, ApprovalDialog, BrandProvider, ChatView, CreateStudioView (:8180), HoloProgressBar, McpWidgetRenderer, ModelPicker, OfficePreview, SettingsDialog, TelemetryHud/View, Charts, Mermaid, Memory
│       ├── lib/               API client, i18n (RU/EN), presets, proxy helpers (with Range/206), Rudex themes, types
│       └── store/             client preferences store
├── gateway/
│   └── gateway.py             single HTTP/WS entry point (:8775 -> :8080 / :9444 / :9443 / :3001 /grafana)
├── models/
│   ├── __init__.py            lazy exports (keeps models.registry FastAPI-free)
│   ├── registry.py            switchboard: seppia, vllm, llamacpp, external, `systemd_unit`, GPU pinning, context policy, PID-safe stop
│   ├── api.py                 /api/models/* router
│   └── profiles.json          template catalog
├── hub/
│   ├── app.py                 model board, GPU view, schema-versioned SQLite benchmark history, model test panel
│   ├── model_tests.py         validator-backed model checks
│   └── style.css              board styling
├── traceproxy/
│   ├── trace_proxy.py         opt-in SSE speed footer / tap
│   ├── aggregator.py          multi-upstream model router
│   └── run.sh                 standalone launcher
├── bin/
│   ├── miyori-model.py        CLI over models.registry (check, list, start, stop, autostart, test)
│   ├── miyori-bench.py        benchmark CLI (T-4.2): raw/agent/mcp median & p95 JSON/MD reports
│   ├── miyori-device.py       outbound HTTP long-poll Device Agent CLI (`--root` sandbox, T-5.1)
│   ├── miyori-skills.py       CLI for git/subtree skills history & rollback
│   └── sync-mcp.sh            generates agent/mcp.json from config/mcp/servers.json
├── config/
│   ├── miyori/                rig profiles.json (GPU 0 + GPU 2, GPU 1 excluded) & miyori.env.example
│   ├── mcp/                   hardened docker-compose.yml (127.0.0.1:9100..9105), servers.json, Dockerfile, miyori_mcp/*
│   ├── observability/         loopback Prometheus (:9091), Jaeger OTLP (:4318/:16686), Grafana (:3001) compose
│   ├── grafana/               miyori-observability.json dashboard
│   ├── litellm/               optional API review-lane config
│   └── librechat/             historical/optional OpenAI-client compose template
├── examples/
│   ├── miyori.env.example     documented MIYORI_* environment variables
│   ├── mcp.example.json       example stdio MCP config
│   └── systemd/               miyori-agent.service, miyori-hub.service, miyori-web.service, miyori-gateway.service
├── tests/                     39 test files (244 tests: 240 pass / 4 skip on Win; no GPU/network)
├── benchmarks/0.2/            ab-three-way, mcp-transport, t19-after-ab, t111-comparative-eval reports + raw JSONs
├── experiments/02-three-way/  tap.py, bench_three.py, ui_bench.py, run-c.sh, report_c.py
├── docs/
│   ├── decisions/             ADR-0001..0011 + TEMPLATE.md
│   ├── 08-PWA-UI-SPEC.md      PWA visual & UX specification
│   ├── 08-STACK-BOM.md        bill of materials (canonical vs future phases)
│   ├── 05-THINKING.md         reasoning-model handling
│   ├── 06-ONEC-RELAY.md       1C OData relay notes
│   └── 00-STACK.md, 01-WIRING.md, 03-BEFORE-PUSH.md, 07-RIG.md   [historical / partially superseded]
├── archive/                   retired topologies, OpenClaw draft, old server snapshot
└── *.ps1                      Windows helpers (BIOS power, 1C SSH tunnel)
```

---

## 4. Live Rig vs Target Topology (`hardpro-llm`, verified 2026-12-15)

Host: `hardpro-llm` (`Ubuntu 24.04.5 LTS`, kernel `6.8.0-151-generic`, EPYC 7543, `3× RTX 3090`, bare-metal BAR1 P2P `OK` 6/6 pairs, booted `2026-12-15 11:00:49`). Checkout `~/miyori-repo` is at `7f5849b` (+8 uncommitted operator edits in `agent/` & `web/`).

### GPU Allocation (`ADR-0009`)

| Card | Live Process (2026-12-15) | VRAM Used | Miyori Ownership |
|---|---|---:|---|
| **GPU 0** | `/srv/models/seppia134/bin/seppia` (`v0.6.4`, CUDA `13.5`) serving Stock `qwen4-35b-a3b` (`UD-IQ4_XS` + `dflash2`, `kv=seal2`, `--embed-host`, `--ctx 524288`, `:8003`; opt-in `qwen4-35b-a3b-sc117` verified `5/5` in `T-1.11`) | `20,515 / 24,576 MiB` | **Primary Miyori brain** (`hardpro-seppia-brain.service`; `T-3.5`, `T-1.3`, `T-1.11` verified) |
| **GPU 1** | Idle (`4 MiB`) | `4 / 24,576 MiB` | **Untouched & undeclared** by Miyori (reserved for external website assistant / experiments) |
| **GPU 2** | Unified `media_router` (`:8180`, `daily` profile): `ed-server` (`:8182`, `flux2-klein`), `tela` (`:8181`, `minimax-h3`/`relayvsr`), `upscaler` (`:8183`, `pulse2x`), plus on-demand `ComfyUI` (`:8199`) | `18,744 / 24,576 MiB` (`daily`) | **Declared `external` (`:8180 /health`)**, driven by `mcp-comfy :9102` (`T-1.11` verified) |

### Ports & Services Cutover Status

| Port | Bind | Service | Live Status (2026-12-15) | Cutover State |
|---:|---|---|---|---|
| **8003** | `0.0.0.0` | `seppia v0.6.4 cu135` (`512K`, `["text","image"]`) | `200` (`hardpro-seppia-brain.service`) | Live (`Stock` default + `SC117` opt-in; `ufw` locked `O-2`) |
| **8180** | `127.0.0.1` | Unified `GPU 2` `media_router` (`:8181` `tela`, `:8182` `ed-server`, `:8183` `upscaler`, `:8199` `ComfyUI`) | `200 /health` (`hardpro-media-router.service`) | **Wired to `mcp-comfy :9102` (`T-1.11` done)** |
| **9100–9105** | `127.0.0.1` | Docker MCP fleet (`Obscura :9100`, `docs :9101`, `comfy :9102`, `onec :9103`, `media :9104`, `shell :9105`) | All 6 `Up` (`config/mcp/docker-compose.yml`) | **Cut over to Miyori** |
| **9091 / 3001 / 16686** | `127.0.0.1` | Observability stack (`Prometheus :9091`, `Grafana :3001`, `Jaeger :4318/:16686`) | All 3 `Up` (`config/observability/`) | **Live (`T-4.1`, `/grafana` via `:8775`)** |
| **9444** | `127.0.0.1` | Agent daemon (`uvicorn agent.app:app`) | `200 /healthz` (`miyori-agent.service` in `~/miyori-repo`) | **Cut over (`T-1.2` done)** |
| **9443** | `127.0.0.1` | Model Hub (`uvicorn hub.app:app`) | `200 /healthz` (`miyori-hub.service` in `~/miyori-repo`) | **Cut over (`T-1.2` done)** |
| **8775** | `0.0.0.0` (LAN) | Gateway (`gateway/gateway.py`) | `200` (`miyori-gateway.service` in `~/miyori-repo`) | **Cut over (`T-1.2` done)** |
| **8080** | `127.0.0.1` | Miyori Studio PWA (`web/`) | `200` (`miyori-web.service` in `~/miyori-repo/web`) | **Cut over (`T-1.2` done)** |
| **9090** | `127.0.0.1` | Traceproxy aggregator | Listening (`hardpro-trace.service`) | Optional opt-in (`ADR-0003`) |
| **8765 / 8766 / 8767** | `127.0.0.1` | Legacy Open WebUI (`:8765`, backed by SpaceWeb reverse tunnel `hardpro-mobile-webui`), storefront widget (`:8766`), 1C catalog (`:8767`) + reverse SSH tunnels | Running (`hardpro-*.service`) | **Protected CPU prod / tunnel contour** (`ADR-0006`, `ADR-0010`) |
| **18935** | `127.0.0.1` | `hardpro-gpustack-pilot` (`v2.3.1`) | `Up` | Separate pilot container |

---

## 5. Canonical Read Order

1. **Start here:** `PROJECT-MAP.md` → `CURRENT-STATE.md` → `ARCHITECTURE.md` → `DECISIONS.md` (`ADR-0009`, `ADR-0010`, `ADR-0011`)
2. **Work & delivery:** `TASK-QUEUE.md` → `ROADMAP.md` → `DEVELOPMENT.md` → `AGENTS.md`
3. **Rig specs & UI:** `docs/08-STACK-BOM.md` → `docs/08-PWA-UI-SPEC.md` → `docs/05-THINKING.md` → `docs/06-ONEC-RELAY.md`
4. **Historical / partially superseded (do not treat as current spec):** `docs/00-STACK.md`, `docs/01-WIRING.md`, `docs/03-BEFORE-PUSH.md`, `docs/07-RIG.md`, `archive/*`
