# ARCHITECTURE.md

Miyori is five cooperating processes plus a catalog file. Nothing is shared in
memory; everything talks HTTP or file state, so any piece can be restarted, moved
to another host, or replaced.

## 1. Layers

| # | Layer | Code | Responsibility |
|---|---|---|---|
| 1 | Entry point | `gateway/gateway.py` | one port, path-prefix routing, WebSocket pass-through |
| 2 | Agent runtime | `agent/core.py`, `agent/tools.py`, `agent/mcp.py` | model loop, tool execution, MCP client |
| 3 | HTTP surface | `agent/app.py`, `hub/app.py` | sessions, SSE streaming, OpenAI-compatible endpoint, panels |
| 4 | State | `agent/store.py`, `models/state.json` | sessions, messages, tool traces, running processes |
| 5 | Model control | `models/registry.py`, `models/api.py` | profiles, GPU pinning, roles, start/stop, context policy |
| 6 | Observation | `traceproxy/`, `hub/model_tests.py` | speed footer, benchmark history, model checks |

Deliberately absent: a second LLM proxy on the hot path, an internal message bus,
a plugin sandbox. Each would be another process to keep alive on a single box.

## 2. Two request paths

**Direct path** — a chat frontend talks to a model:

```
client -> gateway:8775 -> chat frontend / model backend -> stream
```

No agent, no coordinator, no rewrite of the body. `traceproxy` is *not* mounted
here by default; it is an opt-in observability tool (ADR-0003).

**Agent path** — the client asks for work:

```
client -> gateway -> agent:9444 -> model -> tool -> model -> ... -> event stream
```

The agent emits typed events (`status`, `assistant`, `tool`, `tool_result`,
`usage`, `error`, `done`). Any frontend can consume them; the bundled `agent/ui.html`
is one consumer, the OpenAI-compatible endpoint is another.

## 3. Model catalog and GPU policy

`models/profiles.json` is hand-written state, not a discovery result. Each profile
declares backend, GPUs, port, weights, engine flags and a context block. The
registry:

- starts engines with `CUDA_VISIBLE_DEVICES` set, so one card belongs to one model;
- evicts profiles that share a card or a port **before** measuring free VRAM;
- refuses to start when `vram_mib` does not fit, unless memory data is unavailable
  (then the engine decides);
- keeps `state.json` under `flock`, because the board and the agent write it from
  different processes;
- exposes roles (`agent`, `chat`, `media`, ...) as movable labels.

Rules that keep this honest:

1. One GPU is never assumed to be one pool with another. Multi-GPU means TP/PP
   inside one engine that supports it — not "spread the tensors and hope".
2. A profile that must stay loaded (a production model, a shared assistant) should
   not share a card with an evictable profile.
3. Health is `GET /health` on the model port, or `GET /v1/models` for external
   backends. The `/v1/models` answer is the only trustworthy source for
   `max_model_len`.

## 4. Context policy (platform standard: 512K)

`models/registry.py` is the single place that decides how much context a request may
use.

```
context_limits(model) -> {"default": int, "max": int}
assert_fits(model, prompt_tokens, max_tokens) -> int   # or raises
```

- Platform default: **524 288 tokens** (`MIYORI_CONTEXT_DEFAULT`).
- A profile may raise `max`; `default` may not exceed `max`.
- `assert_fits` raises `context_exceeds_model_limit` when the prompt alone does not
  fit, or when fewer than 64 tokens remain for the answer.
- `agent/core.py` calls it on every step, with a deliberately pessimistic estimate
  (characters / 3.5). The engine remains the final authority; the check exists so a
  doomed request fails before it pays for a prefill.

Why 512K: on a single 24 GB card, decode speed is flat between 512K and 1M (167 vs
166 tok/s in our measurements) while time-to-first-token grows roughly 2.7x (92 s vs
266 s at the far end of the window). 512K is the largest budget that stays
interactive. A 1M profile exists in `models/profiles.json` as an explicit,
opt-in choice.

## 5. Tool contracts

| Contract | Owner | Breaks what |
|---|---|---|
| `chat_template_kwargs.enable_thinking=false` | every Qwen-family client | reasoning text lands in `content` |
| `max_tokens >= 12288` for code generation | coding sessions | truncated code that "does not compile" |
| `tools[].function.name` unique across the registry | `agent/tools.py` | model calls the wrong tool or none |
| `mcp__<server>__<tool>` naming | agent, UI, logs | session history and replay |
| event dict schema (`type` + `text`) | agent, UI, OpenAI shim | frontends silently drop events |
| SQLite tables `sessions`, `messages` | agent | history and replay |

## 6. Failure behaviour

| Failure | What happens |
|---|---|
| MCP server dies | tool call returns `{ok: false}`, loop continues; a note is emitted at init |
| Model returns non-200 | turn ends with `error` event; session keeps partial output |
| Model offline and `autostart` set | `launch()` is attempted once, note emitted, then the call fails loudly |
| Gateway backend down | `502 backend not running`, gateway stays up |
| Hub/agent password unset | endpoints answer `503`, they do not fall open |
| Step limit reached | `error` event, work is not silently reported as done |

## 7. Extension points

- **New model backend**: add a profile with `backend: "llamacpp" | "vllm" | "external"`.
- **New tool**: a function in `agent/tools.py` registered in `REGISTRY` + a schema entry.
- **New MCP server**: an entry in `agent/mcp.json` (stdio).
- **New skill**: a `SKILL.md` under `workspace/skills/<name>/`.
- **New panel**: anything that consumes the agent's event stream or the registry API.
