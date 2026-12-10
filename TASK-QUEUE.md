# TASK-QUEUE.md

One bounded task at a time. A task is done when its check is demonstrated, not when
the code exists.

## Now

### T-1.1 — End-to-end run against a real model from this tree

**Why.** The extracted tree has never streamed a completion. Everything else is
built on the assumption that it does.

**Steps**

1. Start `llama-server` (or any OpenAI-compatible backend) with a small model.
2. `MIYORI_MODEL_BASE=... MIYORI_PASS=... python -m uvicorn agent.app:app --port 9444`
3. `curl -u user:pass -N -X POST localhost:9444/api/chat -d '{"text":"say hi"}'`
4. Same through `/v1/chat/completions` with `"stream": true`.
5. Record TTFT, decode tok/s, and whether a tool call round-trips.

**Done when.** Both endpoints stream, one tool call executes, and the numbers are in
`docs/benchmarks/`.

### T-1.2 — systemd verification

Install the three units from `examples/systemd/`, reboot, verify `/healthz` on 9443
and 9444 and chat through 8775 without any manual step.

**Done when.** A reboot is survivable with no shell commands.

### T-1.3 — Context policy against a real engine

Send a request whose prompt plus `max_tokens` exceeds the profile ceiling. Expect
`context_exceeds_model_limit` from the platform. Then raise the ceiling and confirm
the engine agrees (`max_model_len` in `/v1/models`).

**Done when.** Platform and engine report the same ceiling for two profiles (512K and
1M).

## Next

| # | Task | Notes |
|---|---|---|
| T-2.1 | Durable turn state | a restart must not leave a session "working" |
| T-2.2 | Cancellation across reconnects | client disconnect should stop the loop, not orphan it |
| T-3.1 | Per-tool permissions | read-only / write / dangerous, with approval |
| T-3.2 | MCP registry with health | today: a flat JSON file, no timers, no log |
| T-4.1 | Prometheus metrics | requests, tokens, TTFT, tool latency, VRAM |
| T-4.2 | Benchmark CLI | one command, dated report, median + p95 |
| T-5.1 | Device agent | outbound connection, pairing, capability manifest |
| T-6.1 | Web frontend | sessions, diffs, terminal, GPU panel |

## Open questions

1. `agent/ui.html` is a single-file UI kept for zero-build deployment. Keep it, or
   fold it into the Phase 6 frontend and delete it?
2. Should `traceproxy` stay a separate process, or become a middleware flag inside
   the gateway (one less port to watch)?
3. Default engine: llama.cpp only, or ship vLLM profiles enabled?
4. Copyright holder in `LICENSE` / `NOTICE` is the handle "Sayomi". Replace it with a
   legal name? (Needed if the project is ever transferred or enforced.)
