# ARCHITECTURE.md

Miyori is a self-hosted local AI agent workspace built as cooperating HTTP services
plus a Next.js PWA frontend (`ADR-0010`). Nothing is shared in memory; services
communicate over HTTP/SSE or file/SQLite state, so any piece can be restarted,
moved to another host, or replaced without touching the rest.

## 1. Layers

| # | Layer | Code | Responsibility |
|---|---|---|---|
| 1 | Entry point | `gateway/gateway.py` | single TCP entry (`:8775`), path-prefix routing (`/`, `/agent/*`, `/hub/*`, `/grafana/*`), `Connection: close`, WebSocket pass-through |
| 2 | Primary UI | `web/` (Miyori Studio PWA), `agent/ui.html` (fallback) | Next.js 15 + `@assistant-ui/react` PWA (`:8080`, runtime `/agent/*` & `/hub/*` proxy routes with `Range`/`206`), RU/EN, Rudex themes, Recharts/Mermaid, `HoloProgressBar`, `OfficePreview`, `McpWidgetRenderer`, `ModelPicker`, `BrandProvider`, Seppia HUD; `agent/ui.html` fallback |
| 3 | Agent runtime | `agent/core.py`, `agent/workflows.py`, `agent/tools.py`, `agent/mcp.py`, `agent/providers.py`, `agent/ctx_index.py`, `agent/memory_graph.py`, `agent/devices.py`, `agent/skills.py`, `agent/office_preview.py`, `agent/doc_ingest.py`, `agent/voice.py` | streaming turn loop (`enable_thinking=false`, `reasoning_delta`), Orchestrator/Auto-Review, durable SQLite workflows & `BoundedSubagentPool`, tool belt (20 built-in tools), `stdio` + `Streamable-HTTP` MCP (Bearer auth) + declarative widgets, outbound long-poll Device Agent, hybrid vector+BM25 Context Vault, SQLite Temporal KG, git/subtree `SKILL.md` |
| 4 | HTTP & Auth surface | `agent/app.py`, `agent/security.py`, `hub/app.py` | FastAPI endpoints (`:9444` agent, `:9443` hub), OpenAI-compatible `/v1/chat/completions` (`usage`), PBKDF2-HMAC-SHA256 + HttpOnly `miyori_session` cookie + Basic/Bearer auth, `AuthRateLimiter`, CSRF `X-Miyori-Request` + `Origin` guard, SSRF IP pinning (`http_fetch`) |
| 5 | State | `agent/store.py`, `agent/workflows.py`, `agent/ctx_index.py`, `agent/memory_graph.py`, `agent/devices.py`, `models/state.json` | SQLite WAL (`users`, `turns`, `workflows`, `workflow_steps`, `sessions`, `messages`, `memories`, `compaction_snapshots`, `devices`, `kg_entities`, `kg_facts`, strict `owner` isolation), FTS5 BM25 + `ctx_chunk_vec` + `ctx_chunk_meta`, `flock`-guarded running process state |
| 6 | Model control | `models/registry.py`, `models/api.py`, `config/miyori/profiles.json` | profiles, strict 3-GPU pinning (`seppia`, `vllm`, `llama.cpp`, `external`, `systemd_unit`), start/stop with PID start-time verification, 512K context policy |
| 7 | Telemetry & Observation | `agent/telemetry.py`, `agent/observability.py`, `hub/model_tests.py`, `traceproxy/` (opt-in) | live `seppia /v1/stats` + NVML + CPU/RAM/Disk, W3C `traceparent`, redacted `MIYORI_TURN_LOG`, OTLP/HTTP (`Jaeger :4318/:16686`), `>3%` decode alert, Prometheus (`:9091`) + Grafana (`:3001`), benchmark history, optional speed tap (`:9090`) |

Deliberately absent on the direct path: an always-on LLM proxy, an internal message
bus, or heavy external orchestrators (`ADR-0003`, `ADR-0010`).

## 2. Request paths

**Direct path** — a client talks to a local model backend without an agent loop:

```
client -> gateway:8775 -> model backend (:8003) -> stream
```

No agent, no coordinator, no body rewrite. `traceproxy` (`:9090`) is *not* mounted
here by default; it is an opt-in observability tap (`ADR-0003`).

**Agent path** — Miyori Studio (`web/`) or an OpenAI-compatible client runs work:

```
client -> gateway:8775 -> web:8080 / agent:9444 -> seppia:8003 (GPU 0)
                                      ├──> built-in tools / skills / FTS5 vault
                                      ├──> Streamable-HTTP MCP (127.0.0.1:9100..9106, incl. mcp-eis :9106) / stdio MCP
                                      └──> GPU 2 Media Router (:8180), ComfyUI (:8188), BG (:8189), StudioFlow (:8190)
```

The agent emits typed SSE events (`status`, `orchestrator`, `assistant`, `reasoning`,
`tool`, `tool_result`, `compacted`, `usage`, `error`, `done`). Both `web/` and the
zero-build `agent/ui.html` fallback consume them; `/v1/chat/completions` exposes an
OpenAI-compatible surface.

**External API orchestrator path (opt-in)** — when explicitly enabled per user/session:

```
client -> agent:9444 -> external provider (agent/providers.py: OpenAI / Anthropic / Gemini / OpenRouter)
                             └──> delegate_to_local_agent -> local worker (GPU 0 seppia:8003)
```

When disabled (default), there are zero external API calls and zero extra hops.

## 3. Model catalog and strict 3-GPU policy (`ADR-0009`)

`config/miyori/profiles.json` (mirroring `models/profiles.json`) is hand-written
policy, not auto-discovery. On `3x RTX 3090` (reference installation):

- **`GPU 0` (Agent Brain):** `seppia v0.6.4 cu134` (`qwen4-35b-a3b`, 512K default /
  1M opt-in `seal2`), weights + `DFlash2` + `kv=seal2` in VRAM, `--embed-host` and
  native `--vision <mmproj>` (`vision=int8`) in Pinned Host RAM (`+0 MiB` permanent VRAM).
- **`GPU 1` (Reserved):** independently managed workload. Miyori can report hardware
  telemetry for this card. Its model lifecycle stays outside the registry.
- **`GPU 2` (Content Generator & Media Workers):** GPU 2 Media Router (`127.0.0.1:8180`, `backend: "external"`, `health_path: "/health"`, `context: {default: 0, max: 0}`), ComfyUI (`127.0.0.1:8188`), BG removal worker (`127.0.0.1:8189`), StudioFlow-2K worker (`127.0.0.1:8190`), and on-demand voice endpoints (`qwen3-tts :8191`, `qwen3-asr :8193`).

Registry invariants:

- engines launch with explicit `CUDA_VISIBLE_DEVICES`, so one card belongs to one model;
- profiles sharing a card or port are evicted **before** measuring free VRAM;
- `state.json` stays under `flock`, and `stop()` verifies process start time before
  signalling (`_alive()` / `_terminate()` across POSIX and Windows);
- `/v1/models` is the authoritative source for live `max_model_len` and `input_modalities`.

## 4. Context policy (platform standard: 512K, `ADR-0002`)

`models/registry.py` enforces the platform context ceiling:

```
context_limits(model) -> {"default": int, "max": int}
assert_fits(model, prompt_tokens, max_tokens) -> int   # or raises
```

- Platform default: **524,288 tokens** (`MIYORI_CONTEXT_DEFAULT`). Switching models uses
  this working window, capped by the model's limit. Larger engine capacities remain
  visible separately.
- A profile may raise `max` (e.g. `qwen4-35b-a3b-1m` on `seal2`); `default <= max` always.
- Requests exceeding `max` (or leaving fewer than 64 tokens for completion) fail
  explicitly with `context_exceeds_model_limit` — never silently truncated.
- **Two-tier explicit auto-compression (`MIYORI_AUTO_COMPACT_THRESHOLD=0.85`):**
  when a long-horizon session approaches the ceiling, `agent/core.py` leaves the
  static index-0 system prompt untouched (preserving `seppia` KV prefix caching) and
  runs:
  1. **Tier 1 (Zero-LLM Observation Masking):** masks stale bulky tool outputs
     (`>= 1,200` chars) before the recent tail without extra model calls.
  2. **Tier 2 (Structured 5-section handoff):** summarizes older turns without
     splitting `assistant(tool_calls)` + `tool` pairs, archives pre-compaction
     history in `compaction_snapshots`, stores deduplicated `<durable_memories>` in
     `memories`, and emits a visible `compacted` event to the UI.
- **Hybrid Context Vault (`agent/ctx_index.py`) & Temporal KG (`agent/memory_graph.py`):** tool payloads
  `>= 4,096` chars are indexed losslessly per `owner`; payloads `> 16,000` chars are
  externalized with head + tail + `source_id` pointer and retrieved via `ctx_search`
  (BM25 + optional OpenAI-compatible embeddings in `ctx_chunk_vec` / reranker via RRF,
  preserving `<label>:p.<page>:L<start>-L<end>` citations); bi-temporal entity/fact
  history lives in `kg_entities` / `kg_facts` (`memory_graph_add` / `memory_graph_query`).

## 5. Tool & security contracts

| Contract | Owner | Breaks what |
|---|---|---|
| `chat_template_kwargs.enable_thinking=false` (unless Thinking toggled on) | `agent/core.py` | reasoning leaks into `content` and hurts decode speed |
| `effort` (`low`/`medium`/`high`/`max`) -> `max_tokens` / `max_steps` | `agent/core.py` | truncated code generation (`high` -> `12288`) |
| `permission_mode` (`auto`/`no_shell`/`safe_read`) + `disabled_tools` | `agent/core.py`, `agent/tools.py` | enforcement of read-only / no-shell policies |
| `mcp__<server>__<tool>` naming; `type: "image"` saved to `workspace/media/` | `agent/mcp.py` | session replay & prompt base64 bloat |
| `X-Miyori-Request: 1` + `Origin` guard for Basic auth; `HttpOnly` cookie sessions | `agent/security.py`, `agent/app.py` | CSRF & cross-user data isolation (`owner`) |
| `guarded_get` IP pinning + redirect re-check | `agent/security.py`, `agent/tools.py` | SSRF into loopback/LAN |

## 6. Failure behaviour

| Failure | What happens |
|---|---|
| MCP server dies | tool call returns `{ok: false}`, loop continues; init warning emitted |
| Model returns non-200 | turn ends with `error` event; session keeps partial output |
| Model offline and `autostart` set | `launch()` attempted once, status emitted, then explicit error |
| Gateway backend down | `502 backend not running`, gateway stays up |
| Hub/agent password unset | endpoints answer `503`, never fail open |
| Step limit reached | `error` event, never silently reported as done |

## 7. Extension points

- **New model backend:** add a profile with `backend: "seppia" | "llamacpp" | "vllm" | "external"`.
- **New built-in tool:** function in `agent/tools.py` registered in `REGISTRY` + `SCHEMA`.
- **New MCP server:** entry in `config/mcp/servers.json` (`stdio` or `streamable-http`), synced to `agent/mcp.json` via `bin/sync-mcp.sh`.
- **New external API provider:** configured via `/api/providers` (`agent/providers.py`, stored in git-ignored `providers.json`).
- **New skill:** `SKILL.md` under `workspace/skills/<name>/` (or via `/api/skills` CRUD).
- **New UI / panel:** consume `/agent/*` SSE events, `/v1/chat/completions`, `/api/telemetry`, or `/api/models/*`.
