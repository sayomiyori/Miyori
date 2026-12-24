# 08 — THE STACK (bill of materials)

> **Reconciled on 2026-12-13 (`ADR-0010`).** The `today` and `action` columns below reflect the settled Dec 12 stack (`web/` Miyori Studio PWA, FastAPI `agent/`, FTS5 Context Vault, Streamable-HTTP MCP, `agent/telemetry.py`). Target items from `ADR-0008` (`Temporal`, `ToolHive`, `OTel/Grafana/Langfuse`, `OpenClaw`, `MinerU/PaddleOCR`, `Voice`) remain scoped for later phases rather than rewriting `agent/` or `web/`.

Pins marked **[checked]** were read from the GitHub API on 2026-12-11. Pins marked
**[note]** come from the maintainer's list and are not verified here. The `today` column
is what exists in this repository right now, so nobody has to guess how far apart the
two are.

## Hosts

| Host | What it is | What runs there |
|---|---|---|
| the reference installation — 3x RTX 3090 (24 GiB), EPYC 7543, 503 GiB RAM | the rig | everything: models, services, containers |
| Windows bench (`HOME-PC`) | editor and test harness | `pytest`, `compileall`, `compose config`, `web/` (`npm run build`) & browser QA. Nothing is hosted here. |

## Target stack

| # | Slot | Pick | Pin | Today in this tree | Action |
|---|---|---|---|---|---|
| 1 | Gateway / devices | **OpenClaw** | v2026.12.6 **[note]** | `gateway/gateway.py` (prefix router, stdlib) | **adopt** — OpenClaw becomes the device gateway; `gateway.py` stays as a thin local fallback |
| 2 | Orchestration | **Miyori FastAPI core** (`ADR-0010`); PydanticAI optional | `—` | `agent/core.py` + `agent/providers.py` | **keep** settled FastAPI loop & orchestrator; use PydanticAI only if typed sub-agents need it later |
| 3 | Durable workflows | **Temporal** | v1.32.3 **[checked]** (alternative: Hatchet) | none — a turn dies with the request (T-2.1) | **build** |
| 4 | UI | **Miyori Studio PWA** (`web/`, Next.js 15 + `@assistant-ui/react`) | Next.js 15, `@assistant-ui/react@0.15.40` | **implemented** (`web/`, `T-6.1`–`T-6.3`) + `agent/ui.html` fallback | **keep & deploy on rig (`T-1.2`)**; `config/librechat/` is historical/optional |
| 5 | Coding | **OpenCode + Codex CLI** | OpenCode v2.5.1 **[checked]**, Codex CLI **[note]** | none | **adopt** as the agent's coding capability (MCP or CLI worker) |
| 6 | Autonomous coding | **OpenHands** (alt: OpenCode background workers) | **[note]** | none | **later** — after the loop and the UI are stable |
| 7 | Reviewer | **external API endpoint + local challenger** | provider key **[pending]** | `ask_model` tool (`agent/tools.py`), LiteLLM lane configured | **keep** — it is exactly this shape; needs a key |
| 8 | PDF | **MinerU** (alt: Docling) | MinerU 4.4.4 **[checked]**, Docling v2.158.0 **[checked]** | `config/mcp/miyori_mcp/docs_srv.py` (pypdf/docx/xlsx converters) | **replace** the converters with MinerU; Docling as the second opinion |
| 9 | OCR / layout | **PaddleOCR** | v3.8.0 **[checked]** | none | **adopt** |
| 10 | Knowledge / memory | **FTS5 Context Vault + `memories`** (`T-6.1`–`T-6.2`); **Hindsight / Cognee** (Phase 7) | `agent/ctx_index.py` (live); Hindsight/Cognee v1.6.12 **[checked]** | SQLite WAL `memories` + FTS5 BM25 Vault | **keep** Vault + extend with embeddings/graph in Phase 7 |
| 11 | Temporal knowledge graph | **Graphiti** (alt: Cognee graph) | mcp-v1.1.5 **[checked]** | none | **later** |
| 12 | Embeddings | **Qwen3-Embedding** | **[note]** | none | **adopt** with memory |
| 13 | Reranking | **Qwen3-Reranker** | **[note]** | none | **adopt** with memory |
| 14 | Voice runtime | **Pipecat** (alt: LiveKit Agents) | Pipecat v1.18.0 **[checked]**, LiveKit agents 1.9.2 **[checked]** | none | **build** |
| 15 | ASR | **Qwen3-ASR** (alt: faster-whisper) | **[note]** | none | **build** with voice |
| 16 | TTS | **Qwen3-TTS** (alt: F5-TTS) | **[note]** | none | **build** with voice |
| 17 | Content generation | **ComfyUI 0.47 + Comfy-MCP** | ComfyUI 0.47 **[note]** | `config/mcp/miyori_mcp/comfy_srv.py`, `config/mcp/workflows/` | **keep**, align the sidecar with Comfy-MCP |
| 18 | Python MCP | **FastMCP** | v4.2.8 **[checked]** (notes said 4.2.7) | hand-rolled `miyori_mcp/*.py` servers | **rewrite** the sidecars on FastMCP |
| 19 | MCP isolation | **ToolHive** | v0.78.1 **[checked]** | none — the sidecars are one compose file | **adopt** |
| 20 | Browser | **`Obscura --slim`** (`:9100`, default, `ADR-0009`) + Playwright MCP fallback | `@playwright/mcp@0.0.86` (disabled), `h4ckf0r0day/obscura` | `config/mcp/servers.json` + running `:9100` container | **keep** `Obscura --slim` as default; pin image digest (`O-3`) |
| 21 | Skills | **Git-based SKILL.md** | — | `agent/skills.py` (front matter, index, read on demand) | **keep** |
| 22 | Monitoring | **`agent/telemetry.py` + Prometheus `/metrics`** (live); **OTel + Grafana + Langfuse** (Phase 4) | `agent/telemetry.py` (`T-6.3`) | `/agent/api/telemetry` + `/metrics` + `TelemetryHud` + `traceproxy/` | **keep** telemetry & layer OTel/Grafana/Langfuse in Phase 4 |
| 23 | GPU / resource manager | **own, CPU-side** | — | `models/registry.py`: catalog, GPU pinning, eviction, start/stop, VRAM checks | **keep** — this is the piece the stack does not have a competitor for |
| 24 | Inference engine | **seppia** | `v0.6.4 cu134` live on `:8003` (`main cu135` / `SC117` benchmarked in `qwen4-35b-a3b-lab`) | `config/miyori/profiles.json`, `UD-IQ4_XS` + `DFlash2`, `kv=seal2`, 512K + Host-RAM `--vision` | **keep** (`T-1.11` evaluates `main cu135`) |

## What this changes in the tree

| Change | Consequence |
|---|---|
| LibreChat is no longer the product UI (ADR-0008) | `config/librechat/` stays as the bench UI and the stopgap; `librechat.yaml` keeps one endpoint, one model id |
| OpenClaw returns as the gateway (ADR-0008, reverses D17's retirement) | `archive/openclaw-gateway.json5` comes back as a starting point; `gateway/gateway.py` demoted |
| The loop moves to PydanticAI + Temporal (ADR-0008) | `agent/core.py` becomes a thin adapter while the tools, catalog, context policy and store stay |
| The MCP fleet is rebuilt on FastMCP and isolated with ToolHive | `config/mcp/miyori_mcp/*.py` are prototypes now, not the deliverable |
| Memory, voice, documents and monitoring are new subsystems | ROADMAP phases 7 (memory), 8 (documents), 9 (voice), and Phase 4 (observability) get real entries |

## Ports

| Port | Service | Notes |
|---|---|---|
| 8003 | seppia — qwen4-35b-a3b (512K) | LAN |
| 8013 | seppia — 1M opt-in | LAN |
| 8083 | vision — Qwen3.8-27B + mmproj | LAN |
| 8188 | ComfyUI | card 2 |
| 8080 | LibreChat (bench/stopgap) | `127.0.0.1` |
| 9444 | Miyori agent | `127.0.0.1` |
| 3000 | Next.js app (planned) | behind the tunnel |
| 18789 | OpenClaw gateway | loopback or tailnet; owner credential |
| 7233 | Temporal frontend | loopback |
| 9101-9105 | MCP sidecars (FastMCP rewrite) | compose network |

## Data

| Thing | Where |
|---|---|
| weights | Configured weights directory (seppia tree, DFlash2, 27B gguf + projector) |
| sessions | `$MIYORI_ROOT/agent/sessions.sqlite` |
| switchboard state | `$MIYORI_MODELS_DIR/state.json` |
| memory | Hindsight / Cognee stores (planned) |
| UI | LibreChat `config/librechat/data/`; Next.js app its own DB |
| secrets | `config/miyori/miyori.env`, `config/librechat/.env`, `config/mcp/.env`, OpenClaw token — all 600, none tracked |

## Not in this stack

| Thing | Why not |
|---|---|
| Open WebUI | rejected by the maintainer; retired (D17) |
| LibreChat `agents` endpoint / `mcpServers` / tool approval | a second loop with a second policy (ADR-0005) |
| llama.cpp as the primary engine | seppia is 3-5x faster on this box at the same weights |
| One menu entry per backend | one model id, capabilities behind the agent (ADR-0006) |
| Windows as a host | the bench edits and tests; the rig serves |

## Order of work

1. **Loop and durability** — PydanticAI adapter, then Temporal so a turn survives a restart.
2. **Gateway** — OpenClaw in front, devices and channels.
3. **UI** — Next.js + AI SDK; LibreChat keeps the seat warm.
4. **Documents and memory** — MinerU/PaddleOCR/Docling, Hindsight/Cognee, embeddings, rerank.
5. **Tools** — FastMCP rewrite, ToolHive isolation, Playwright pin bump.
6. **Voice and content** — Pipecat, Qwen3 ASR/TTS; Comfy-MCP.
7. **Observability** — OTel, Prometheus, Grafana, Langfuse; retire the trace footer.
