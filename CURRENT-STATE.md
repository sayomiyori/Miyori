# CURRENT-STATE.md

**Version 0.1.0.** This is the state of the public extraction, not a marketing page.
Verified items were actually executed; unverified items are marked as such.

## 1. What works

| Area | State | Evidence |
|---|---|---|
| Agent loop with tool calls | works | runs in daily use on a local Qwen-class model; tool calls, streaming and step budget exercised |
| Tool belt (12 tools) | works | `shell`, file tools, `grep`, `http_fetch`, `web_search`, `model_list`, `gpu_status`, skills |
| MCP stdio client | works | JSON-RPC 2025-06-18; `initialize`, `tools/list`, `tools/call`; tools exposed as `mcp__server__tool` |
| Skills index | works | `SKILL.md` front matter parsed, body read on demand, listed in the system prompt |
| Session store | works | SQLite WAL, sessions + messages + tool traces |
| Model switchboard | works | profiles, GPU pinning, eviction, roles, start/stop/restart, VRAM check, catalog check |
| Context policy (512K) | implemented | `context_limits` / `assert_fits`, enforced in the agent loop; covered by tests |
| Hub (board + bench + tests) | works | live profiles, GPU panel, benchmark history in SQLite, model test panel |
| Gateway | works | prefix routing, WebSocket pass-through, `Connection: close` isolation |
| Trace proxy | works, optional | appends elapsed / tok/s / TTFT / tokens to a stream |
| Host report model | works | read-only OpenAI-compatible "model" that reports models, GPU memory, disks |
| Test suite | 38 tests | `python -m pytest -q` |
| License | Apache-2.0 | `LICENSE`, `NOTICE`, `pyproject.toml` |

## 2. What is not here

| Missing | Why it matters |
|---|---|
| `workspace/` content | user projects and skills stay private; the directory is created on first run |
| Web chat frontend | the gateway expects one at `:8080`; any OpenAI-compatible UI works |
| Auth beyond Basic / Bearer | no per-user roles, no tokens per device, no audit trail |
| MCP transport other than stdio | `url` is accepted in config but raises a clear error |
| Durable task queue | a turn lives inside one HTTP request; a restart loses an in-flight turn |
| Windows shell tool | `shell` uses `bash`; on Windows the agent loses that tool |
| Vision / ASR / TTS | out of scope for 0.1.0 |

## 3. Verified on this extraction

```
python -m pytest -q                 -> 38 passed
python -m compileall -q agent gateway models hub traceproxy bin   -> clean
```

Import-time checks: `agent.app`, `hub.app`, `models.registry` import without a
catalog, without `nvidia-smi` and without a GPU.

## 4. Not verified (honest list)

- **End-to-end request against a real model** from this copy: the model backends
  live on a separate host and were not touched during extraction. The code paths
  are unchanged from the deployment where they run daily, but this exact tree has
  not streamed a completion.
- **`launch()` with a real engine**: needs `llama-server`/`vllm` present and a real
  weights path.
- **MCP servers via `npx`**: needs Node and network access at first start.
- **systemd units**: written from the working deployment, not installed here.
- **Windows path handling** in `shell`-dependent flows.

## 5. Known rough edges

1. `agent/core.py` estimates prompt size by characters; a tool-heavy session can
   still hit the engine limit before the estimate does.
2. The hub stores benchmark history in SQLite without a schema version.
3. `traceproxy` defaults to a fixed port map (`run.sh`), which is a convenience,
   not a policy.
4. The OpenAI-compatible agent endpoint ignores `tools` in the incoming request: it
   always uses its own tool belt.
5. No rate limiting on any endpoint.
