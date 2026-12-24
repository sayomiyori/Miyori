# 01 — WIRING, PORTS, TOOL BUDGET

> **Historical snapshot — partially superseded by `ADR-0009` and `ADR-0010` (2026-12-13).**
> The `:8080` frontend slot is now Miyori Studio PWA (`web/`) rather than LibreChat, `:9100` (`Obscura --slim`) is the default browser MCP, and Vision runs natively inside `seppia` on `GPU 0`. See [PROJECT-MAP.md](../PROJECT-MAP.md) and [CURRENT-STATE.md](../CURRENT-STATE.md) for live ports and cutover status.

## 1. What talks to what

```
phone / laptop / tablet browser
        │  https (LAN or tunnel)
        ▼
  :8080  LibreChat  ──► :8775 Miyori gateway ──► model backend (local, direct path)
        │                      │                       8003 / 8004 / ...
        │                      ├──► :9444 miyori agent (its own tool loop, unchanged)
        │                      └──► :9443 hub (board, GPU view)
        │
        ├──► :4000 LiteLLM ──► qwen4 API / other paid models   (agent review lane only)
        │
        └──► MCP sidecars (persistent HTTP):
               :9101 docs    read/write/convert documents
               :9102 comfy   GPU-2 image + video generation
               :9103 onec    optional OData connector, read-only by default
               :9104 media   image/video analysis through the vision model
               :9105 shell   server work (local container + SSH targets)
               stdio: playwright (browser), filesystem
```

LibreChat keeps port `3080` inside the container and is published on `8080`, which is the
port Miyori's gateway already expects for "the chat frontend". No gateway change needed.

## 2. Request paths

**Plain chat, local model.** Browser -> LibreChat -> `Miyori Local` custom endpoint
(`gateway:8775/v1`) -> backend. Two hops, no proxy, no LiteLLM. Same latency shape as
chatting to the gateway directly.

**Agent turn with tools.**

```
LibreChat agents endpoint
  -> builds message list, applies tool policy
  -> model call (Miyori Local | LiteLLM depending on the spec)
  -> tool_calls
  -> MCP client: JSON-RPC over persistent HTTP to one sidecar
  -> tool result (text or inline image, <= MCP_IMAGE_DATA_MAX_BYTES)
  -> next model call
```

**Generation on GPU-2.** The `comfy` sidecar holds an HTTP session to ComfyUI (`:8188`) and
the API-format workflow JSON. One tool call fills the template, queues the prompt, polls
`/history`, pulls `/view`, and returns an MCP `image` content block. LibreChat renders it in
the message. The generation never touches card-1 or the model card; ComfyUI owns card-2.

**Video.** Same path, but the result is a file path plus a URL served by the `comfy` sidecar
(`/out/<name>`). Chat clients cannot inline mp4 reliably; the link opens or downloads.

**1C.** `onec` sidecar speaks OData to the published base. Read tools are always on. Write
tools are compiled in but refuse unless `ONEC_ALLOW_WRITE=1`, and the entity allowlist is a
hard env gate (`ONEC_ENTITIES`) so the model cannot wander into a document it was never
meant to see.

## 3. The latency budget

Where a rig like this loses the speeds it earned, and the setting that prevents each:

| Cause | Effect | Setting |
|---|---|---|
| Every MCP tool schema pasted into every request | +3k-15k prefill tokens/turn | `deferred_tools` capability + `deferLoading` per spec |
| Tool results dumped whole into context | context growth, prefill creep | `maxToolResultChars` on the endpoint, per-server output caps |
| MCP server spawned per call | 200-800 ms cold handshake | persistent `streamable-http` sidecars, `initTimeout` set |
| Second proxy on the local path | one extra decode loop per token | LiteLLM confined to API models; direct path untouched |
| Title generation on the big model | a whole extra generation per new chat | `titleModel` pinned to a cheap/local model, `titleTiming: immediate` |
| Oversized images inlined | payload stalls the stream | server-side downscale before encode; 10 MiB hard cap |
| Agent recursion runaways | minutes of silent work | `recursionLimit: 12`, `maxRecursionLimit: 40`, `maxSubagents: 6` |
| Background tasks nobody watches | worker pinned, queue stalls | `runInBackground` only on `execute_code`, per spec |

`streamRate` is deliberately left at default. It throttles the *client render* to smooth
SSE, and lowering it below the model's decode rate is the classic way a fast local model
feels slow. Change it only against a measurement.

## 4. Numbers that are policy, not taste

- Context default **524 288** tokens. A request that does not fit is rejected with
  `context_exceeds_model_limit`; nothing is silently truncated. Profiles may raise `max`.
- `context.default <= context.max` always; a profile that breaks it is a state error.
- One card, one model. `CUDA_VISIBLE_DEVICES` comes from the profile, never from ambient env.
- Card-1 (site assistant) and card-2 (content generation) are not managed by this fleet.
  Their profiles are declared with `autostart: false` so the registry never evicts them.
- Gateway stays the only public entry. LibreChat is reachable through it; publishing `8080`
  to the internet directly bypasses the single-auth story and is not supported.

## 5. Failure behaviour

| Failure | What the user sees |
|---|---|
| Local backend down | LibreChat 502 on that endpoint; the other endpoints keep working |
| LiteLLM down | `qwen4-review` spec errors; local specs unaffected (no global dependency) |
| ComfyUI busy or down | `comfy_status` reports the queue; generation tool returns an explicit error |
| 1C unreachable | tool returns `{"ok": false, "error": ...}`; the agent can read it and report |
| MCP sidecar dead | that server's tools vanish after the circuit breaker trips; the rest of the rig runs |
| Password/secret missing | Miyori returns 503 by design; LibreChat endpoint call fails loudly, never silently |

## StudioFlow worker

Run `bin/miyori-studioflow-worker.py` in the environment with the image processing
packages and model weights installed. Set `MIYORI_STUDIOFLOW_DIR` to the StudioFlow
checkout and `MIYORI_STUDIOFLOW_MODELS_DIR` to a separate weights directory when
needed. Set `MIYORI_STUDIOFLOW_KANDINSKY_ENGINE_DIR` when the Kandinsky Python
package is available in a checkout instead of being installed. Bind the worker
to loopback and use `MIYORI_STUDIOFLOW_WORKER_URL` in the agent when overriding its
default worker address.
