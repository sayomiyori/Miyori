# 08 — THE STACK (bill of materials)

The approved stack, one row per component. Everything here is decided; the `state`
column says whether it has been run, not whether it is agreed. Rationale and the roads
not taken live in `docs/00-STACK.md` and the ADRs; this file is the shopping list.

Decided 2026-12-11. Supersedes the slot table in `docs/00-STACK.md` where they differ.

## Hosts

| Host | What it is | What runs there |
|---|---|---|
| `hardpro-llm` — 3x RTX 3090 (24 GiB each), EPYC 7543, 503 GiB RAM, `192.168.88.202` | the rig | every service in this document |
| Windows bench (`HOME-PC`) | editor and test harness | `pytest`, `compileall`, `docker compose config`, a LibreChat container for UI checks against the rig. **Nothing is hosted here.** |

## Services

| # | Component | Exact version / pin | Role | Port | Starts as | Config | State |
|---|---|---|---|---|---|---|---|
| 1 | **seppia** (inference engine) | v0.6.4 `cu134`; weights `UD-IQ4_XS`; drafter `DFlash2`; `kv=seal2`; `--embed-host`; ctx 524288 | answers `/v1/chat/completions` for qwen4-35b-a3b | 8003 | `bin/miyori-model.py start qwen4-35b-a3b` or a systemd unit | `config/miyori/profiles.json` | **live**, verified (`max_model_len: 524288`) |
| 2 | **Miyori agent** | `miyori 0.1.0`, FastAPI 0.138.1 / uvicorn 0.49.0 / httpx 0.28.1 / pydantic 2.12.5 (`constraints.txt`), Python 3.11+ | the loop: tools, MCP, sessions, context policy, routing for review and vision | 9444 | `examples/systemd/miyori-agent.service` (`Restart=always`) | `config/miyori/miyori.env` | **live** on the bench, service not yet installed on the rig |
| 3 | **LibreChat** (UI) | `ghcr.io/danny-avila/librechat@sha256:c5db3331b845e1f289f8d04c0c77936c4bbe372f76730a804abc1c37e44d23a9`, config schema 1.3.13 | the only UI: one endpoint, one model id | 8080 (loopback) | `config/librechat/docker-compose.yml` (`restart: unless-stopped`) | `config/librechat/librechat.yaml` + `.env` | **live** on the bench; rig deployment pending |
| 4 | **MongoDB** | `mongo:7` | LibreChat sessions | internal | same compose | — | **live** |
| 5 | **Meilisearch** | `getmeili/meilisearch:v1.12` | LibreChat search | internal | same compose | — | **live** |
| 6 | **LiteLLM** | `ghcr.io/berriai/litellm:main-stable` | the review lane: API models only, never on the local path | internal 4000 | same compose | `config/litellm/litellm.yaml` | running, **unverified** (no provider keys) |
| 7 | **Qwen3.8-27B + mmproj** (vision) | llama.cpp, `Qwen3.8-27B-UD-Q5_K_M.gguf` + `mmproj-qwen3.8-27b-f16.gguf`, ctx 32768 | vision capability behind the agent | 8083 | agent starts it on first `ask_model` (`autostart: true`) | `config/miyori/profiles.json` | **declared**, first launch pending on the box |
| 8 | **MCP fleet** — docs / comfy / onec / media / shell / obscura | `h4ckf0r0day/obscura` (Rust, no Chromium); five Python sidecars from `config/mcp/Dockerfile` | the agent's tool surface, streamable HTTP | 9101-9105, 3000, none published | `config/mcp/docker-compose.yml` | `config/mcp/servers.json`, `.env` | built, **not consumed yet** (agent is stdio-only, T-3.4) |
| 9 | **gateway** | `gateway/gateway.py`, stdlib | single public entry: `/hub`, `/agent`, `/` | 8775 | systemd or `python gateway/gateway.py` | env | code works; **not the plan's front door** — LibreChat is reached directly on loopback behind the tunnel |
| 10 | **hub** | `hub/app.py` | model board, GPU panel, bench history, model tests | 9443 | systemd | env | works, optional |
| 11 | **trace proxy** | `traceproxy/trace_proxy.py` | optional speed footer, off the direct path | 9090 | systemd | env | optional, unused in the current path |

## Data and state

| Thing | Where | Notes |
|---|---|---|
| model weights | `/srv/models/weights/` | seppia tree, DFlash2 drafter, 27B gguf + projector |
| agent sessions | `$MIYORI_ROOT/agent/sessions.sqlite` | SQLite WAL |
| switchboard state | `$MIYORI_MODELS_DIR/state.json` | running pids, identity, ports |
| LibreChat | `config/librechat/data/` (mongo, meili, uploads) | container volumes, gitignored |
| agent workspace | `$MIYORI_WORKSPACE` | projects, skills, files the tools may touch |
| secrets | `config/miyori/miyori.env`, `config/librechat/.env`, `config/mcp/.env` | mode 600, never tracked |

## Ports, one list

| Port | Service | Exposure |
|---|---|---|
| 8003 | seppia (qwen4-35b-a3b) | rig, LAN (the bench and the UI reach it) |
| 8013 | seppia, 1M profile (opt-in) | rig |
| 8083 | vision (Qwen3.8-27B) | rig |
| 8188 | ComfyUI | rig, card 2 |
| 8080 | LibreChat | `127.0.0.1` only; reach it through the tunnel |
| 9444 | Miyori agent | `127.0.0.1` only |
| 9443 / 8775 / 9090 | hub / gateway / trace | optional, loopback |
| 9101-9105, 3000 | MCP sidecars | compose network, not published |

## Not in this stack

| Thing | Why not |
|---|---|
| Open WebUI | rejected by the maintainer; retired, not migrated (D17) |
| OpenClaw | topology B is archived; the loop is Miyori's (ADR-0005) |
| LibreChat `agents` endpoint, `mcpServers`, tool approval | a second loop with a second policy (ADR-0005) |
| llama.cpp as the primary engine | seppia is 3-5x faster on this box at the same weights; llama.cpp stays as a backend for other profiles |
| Windows as a host | the bench edits and tests; the rig serves |
| One menu entry per backend | one model id, capabilities behind the agent (ADR-0006) |

## What is still missing to call it deployed

1. `miyori-agent.service` enabled on the rig, plus the LibreChat compose stack there.
2. First launch of `qwen-vl-27b` on the box (paths from the 2026-12-10 snapshot).
3. A LiteLLM provider key, so the review lane is real.
4. T-3.4: a streamable-HTTP MCP client in the agent, so the fleet is consumed by the only
   consumer left.
