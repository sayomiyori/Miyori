# 08 — THE STACK (bill of materials)

The approved stack. Two sources produced it: the maintainer's notes (the priority set,
2026-12-11) and what this repository already runs. Where they disagree, the notes win —
they are the target, the tree is the current state.

Pins marked **[checked]** were read from the GitHub API on 2026-12-11. Pins marked
**[note]** come from the maintainer's list and are not verified here. The `today` column
is what exists in this repository right now, so nobody has to guess how far apart the
two are.

## Hosts

| Host | What it is | What runs there |
|---|---|---|
| `hardpro-llm` — 3x RTX 3090 (24 GiB), EPYC 7543, 503 GiB RAM, `192.168.88.202` | the rig | everything: models, services, containers |
| Windows bench (`HOME-PC`) | editor and test harness | `pytest`, `compileall`, `compose config`, a LibreChat container for UI checks. Nothing is hosted here. |

## Target stack

| # | Slot | Pick | Pin | Today in this tree | Action |
|---|---|---|---|---|---|
| 1 | Gateway / devices | **OpenClaw** | v2026.12.6 **[note]** | `gateway/gateway.py` (prefix router, stdlib) | **adopt** — OpenClaw becomes the device gateway; `gateway.py` stays as a thin local fallback |
| 2 | Orchestration | **PydanticAI** | v2.80.0 **[checked]** | `agent/core.py` — a hand-written loop | **replace** the loop; keep the tools, the catalog and the context policy |
| 3 | Durable workflows | **Temporal** | v1.32.3 **[checked]** (alternative: Hatchet) | none — a turn dies with the request (T-2.1) | **build** |
| 4 | UI | **Next.js + AI SDK 7.1 + MCP Apps** | AI SDK 7.1 **[note]** | LibreChat (container, digest-pinned) | **build**; LibreChat is demoted to the bench UI and a stopgap |
| 5 | Coding | **OpenCode + Codex CLI** | OpenCode v2.5.1 **[checked]**, Codex CLI **[note]** | none | **adopt** as the agent's coding capability (MCP or CLI worker) |
| 6 | Autonomous coding | **OpenHands** (alt: OpenCode background workers) | **[note]** | none | **later** — after the loop and the UI are stable |
| 7 | Reviewer | **external API endpoint + local challenger** | provider key **[pending]** | `ask_model` tool (`agent/tools.py`), LiteLLM lane configured | **keep** — it is exactly this shape; needs a key |
| 8 | PDF | **MinerU** (alt: Docling) | MinerU 4.4.4 **[checked]**, Docling v2.158.0 **[checked]** | `config/mcp/miyori_mcp/docs_srv.py` (pypdf/docx/xlsx converters) | **replace** the converters with MinerU; Docling as the second opinion |
| 9 | OCR / layout | **PaddleOCR** | v3.8.0 **[checked]** | none | **adopt** |
| 10 | Knowledge / memory | **Hindsight** (alt: Cognee) | Hindsight `hindsightai/hindsight` **[checked: exists, 70k stars]**, Cognee v1.6.12 **[checked]** | `agent/store.py` — SQLite sessions only | **build** — session store stays as the raw log, memory is a new layer |
| 11 | Temporal knowledge graph | **Graphiti** (alt: Cognee graph) | mcp-v1.1.5 **[checked]** | none | **later** |
| 12 | Embeddings | **Qwen3-Embedding** | **[note]** | none | **adopt** with memory |
| 13 | Reranking | **Qwen3-Reranker** | **[note]** | none | **adopt** with memory |
| 14 | Voice runtime | **Pipecat** (alt: LiveKit Agents) | Pipecat v1.18.0 **[checked]**, LiveKit agents 1.9.2 **[checked]** | none | **build** |
| 15 | ASR | **Qwen3-ASR** (alt: faster-whisper) | **[note]** | none | **build** with voice |
| 16 | TTS | **Qwen3-TTS** (alt: F5-TTS) | **[note]** | none | **build** with voice |
| 17 | Content generation | **ComfyUI 0.47 + Comfy-MCP** | ComfyUI 0.47 **[note]** | `config/mcp/miyori_mcp/comfy_srv.py`, `config/mcp/workflows/` | **keep**, align the sidecar with Comfy-MCP |
| 18 | Python MCP | **FastMCP** | v4.2.8 **[checked]** (notes said 4.2.7) | hand-rolled `miyori_mcp/*.py` servers | **rewrite** the sidecars on FastMCP |
| 19 | MCP isolation | **ToolHive** | v0.78.1 **[checked]** | none — the sidecars are one compose file | **adopt** |
| 20 | Browser | **Playwright MCP** (alt: Browser Use) | v0.0.87 **[checked]**, Browser Use 1.0.12 **[checked]** | `servers.json`: `@playwright/mcp@0.0.86`, Obscura sidecar | **keep**, bump the pin; Obscura stays as the fast read-only engine |
| 21 | Skills | **Git-based SKILL.md** | — | `agent/skills.py` (front matter, index, read on demand) | **keep** |
| 22 | Monitoring | **OTel + Prometheus + Grafana + Langfuse** | **[note]** | `traceproxy/` speed footer only | **build** — replaces the footer as the real answer |
| 23 | GPU / resource manager | **own, CPU-side** | — | `models/registry.py`: catalog, GPU pinning, eviction, start/stop, VRAM checks | **keep** — this is the piece the stack does not have a competitor for |
| 24 | Inference engine | **seppia** (not in the notes, already decided here) | v0.6.4 `cu134`, `UD-IQ4_XS` + `DFlash2`, `kv=seal2`, 512K | `config/miyori/profiles.json`, live on 8003 | **keep** |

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
| weights | `/srv/models/weights/` (seppia tree, DFlash2, 27B gguf + projector) |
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
