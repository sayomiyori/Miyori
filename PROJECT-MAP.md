# Project map

Miyori contains the agent runtime, the web workspace, the model catalog and
reproducible deployment examples.

- [Architecture](ARCHITECTURE.md) defines service boundaries and request paths.
- [Current state](CURRENT-STATE.md) describes available capabilities and the checks
  relevant to a deployment.
- [Development](DEVELOPMENT.md) provides contributor commands.
- [Decisions](DECISIONS.md) and [ADRs](docs/decisions/) record architecture choices.
- [Benchmark reports](benchmarks/0.2/) record results and test conditions.
- [qwen4-35b-a3b-lab](https://github.com/sayomiyori/qwen4-35b-a3b-lab) and
  [rtx3090-videogen-lab](https://github.com/sayomiyori/rtx3090-videogen-lab)
  provide separate model and media experiments.

## Repository tree (`sayomiyori/Miyori`)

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
│   ├── catalog_filters.py     deterministic EIS catalog filters (size, brand, price, category) and conflict checks
│   ├── core.py                model loop, 512K budget, two-tier compaction, orchestrator/auto-review, MCP bootstrap
│   ├── ctx_index.py           SQLite FTS5 BM25 + optional vector/reranker RRF Context Vault with page/line citations
│   ├── devices.py             outbound HTTP long-poll Device Agent registry & command broker
│   ├── doc_ingest.py          server-side PDF/DOCX/PPTX/XLSX/OCR ingestion pipeline for Context Vault
│   ├── eis_catalog.py         EIS catalog query planner, attribute guards and response formatter
│   ├── mcp.py                 stdio + persistent Streamable-HTTP (2025-06-18) MCP client + declarative widget validator
│   ├── memory_graph.py        SQLite bi-temporal Knowledge Graph (`kg_entities`, `kg_facts`, `as_of`)
│   ├── observability.py       W3C `traceparent`, secret-redacted `MIYORI_TURN_LOG`, async OTLP/HTTP exporter & Langfuse sink
│   ├── office_preview.py      server-side `.pptx`/`.docx`/`.xlsx`/`.csv`/`.zip` preview parser
│   ├── prompts.py             role/account and per-model system prompt adapters & overrides
│   ├── providers.py           external API providers (openai, anthropic, gemini, openrouter, opencode, etc.) + delegation + review lane
│   ├── security.py            CSRF/Origin guard + `AuthRateLimiter` + SSRF DNS-pinning transport
│   ├── skills.py              SKILL.md front-matter index, CRUD, and git/subtree versioning
│   ├── status_report.py       read-only host report helper
│   ├── store.py               SQLite WAL store (users, turns, sessions, messages, memories, projects, snapshots)
│   ├── telemetry.py           live seppia / NVML / proc stats + `>3%` regression alert + Prometheus metrics
│   ├── temporal_bridge.py     optional Temporal workflow engine bridge for durable executions
│   ├── tools.py               built-in tool belt (20 tools: shell, files, grep, http_fetch, web_search, models, gpu, skills, ctx_*, doc_ingest, memory_graph_*, device_exec)
│   ├── ui.html                zero-build dual-theme chat fallback UI (live delta streaming)
│   ├── voice.py               ASR/TTS audio routing helpers
│   └── workflows.py           SQLite durable workflows & `BoundedSubagentPool`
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
│   ├── miyori-bench.py        benchmark CLI (T-4.2): raw/agent/mcp median & p95 JSON/MD reports
│   ├── miyori-bg-worker.py    GPU/CPU BiRefNet background removal worker (:8189, ADR-0009 GPU pinning)
│   ├── miyori-device.py       outbound HTTP long-poll Device Agent CLI (`--root` sandbox, T-5.1)
│   ├── miyori-gvisor-setup.sh helper script for optional gVisor container runtime setup
│   ├── miyori-library-import.py skills, plugin packs, DESIGN.md & MCP catalog importer
│   ├── miyori-model.py        CLI over models.registry (check, list, start, stop, autostart, test)
│   ├── miyori-reindex.py      CLI to reindex Context Vault sources
│   ├── miyori-skills.py       CLI for git/subtree skills history & rollback
│   ├── miyori-studioflow-worker.py GPU StudioFlow-2K restoration HTTP worker (:8190)
│   ├── miyori-temporal-worker.py durable workflow Temporal worker runner
│   └── sync-mcp.sh            generates agent/mcp.json from config/mcp/servers.json with Bearer auth
├── config/
│   ├── miyori/                rig profiles.json (GPU 0 + GPU 2, GPU 1 excluded) & miyori.env.example
│   ├── mcp/                   hardened docker-compose.yml (127.0.0.1:9100..9106, incl. mcp-eis :9106), servers.json, Dockerfile, miyori_mcp/*
│   ├── observability/         loopback Prometheus (:9091), Jaeger OTLP (:4318/:16686), Grafana (:3001) compose
│   ├── grafana/               miyori-observability.json dashboard
│   ├── langfuse/              optional self-hosted Langfuse LLM observability compose
│   ├── retrieval/             optional Qdrant + vector/reranker retrieval sidecar
│   ├── temporal/              optional pinned Temporal server compose (1.10.2)
│   ├── litellm/               optional API review-lane config
│   └── librechat/             historical/optional OpenAI-client compose template
├── examples/
│   ├── miyori.env.example     documented MIYORI_* environment variables
│   ├── mcp.example.json       example stdio MCP config
│   └── systemd/               miyori-agent.service, miyori-hub.service, miyori-web.service, miyori-gateway.service
├── tests/                     79 test files (500+ automated unit/integration/UI-contract tests; no GPU/network)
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
