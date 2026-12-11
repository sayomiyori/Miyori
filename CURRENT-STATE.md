# CURRENT-STATE.md

**Version 0.1.0.** State of the public extraction, not a marketing page.

Last verified: 2026-12-11, Windows, Python 3.14, gitleaks 8.30.1.

**Repository state:** 55 files staged, 0 commits, no remote. The staged set is the
frozen control snapshot. On top of it the working tree carries uncommitted work:
the Windows platform fix in `models/registry.py`, its new test file, and this
documentation pass. Nothing is pushed anywhere.

## 1. What works

| Area | State | Evidence |
|---|---|---|
| Agent loop with tool calls | works | runs in daily use on a local Qwen-class model; tool calls, streaming and step budget exercised |
| Tool belt (12 tools) | works | `shell`, file tools, `grep`, `http_fetch`, `web_search`, `model_list`, `gpu_status`, skills |
| MCP stdio client | works | JSON-RPC 2025-06-18; `initialize`, `tools/list`, `tools/call`; tools exposed as `mcp__server__tool` |
| Skills index | works | `SKILL.md` front matter parsed, body read on demand, listed in the system prompt |
| Session store | works | SQLite WAL, sessions + messages + tool traces |
| Model switchboard | works | profiles, GPU pinning, eviction, roles, start/stop/restart, VRAM check, catalog check |
| Process liveness and stop, cross-platform | works | POSIX and Windows paths split; verified on Windows (56 pass) and on Linux (56 pass, 17/17 runtime checks) |
| Context policy (512K) | implemented | `context_limits` / `assert_fits`, enforced in the agent loop; covered by tests |
| Hub (board + bench + tests) | works | live profiles, GPU panel, benchmark history in SQLite, model test panel |
| Gateway | works | prefix routing, WebSocket pass-through, `Connection: close` isolation |
| Trace proxy | works, optional | appends elapsed / tok/s / TTFT / tokens to a stream |
| Host report model | works | read-only OpenAI-compatible "model" that reports models, GPU memory, disks |
| Test suite | **115 tests** (111 pass, 4 skipped by platform) | `python -m pytest -q` |
| License | Apache-2.0 | `LICENSE`, `NOTICE`, `pyproject.toml` |
| Three-way bench harness (0.2) | ready, **not run** | `raw` / `agent` / `tap` scenarios, VRAM sampling, p50/p95; lives outside the repo until the first commit |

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

Windows:

```
python -m pytest -q                    -> 111 passed, 4 skipped in 8.3s
python -m compileall -q agent gateway models hub traceproxy bin tests  -> clean
```

Linux (Python 3.12.3, isolated venv, repo copied as-is — measured before the
security remediation):

```
python -m pytest -q                    -> 56 passed, 2 skipped in 0.96s
runtime checks (T-1.4)                 -> 17/17 passed, exit 0
```

The Linux suite needs one re-run after the remediation commit; the new tests are
platform-independent, but that run has not happened yet.

### Security remediation (2026-12-11)

Applied after the pre-publication audit; see D16 in `DECISIONS.md`.

| Finding | Change |
|---|---|
| M1 | `hub/app.py`: the undefined `CATALOG_TOKEN` branch and the hard-coded "manager" target are gone; per-target creds come from `api_key_env` |
| M2 | `agent/security.py`: state-changing requests authenticated with Basic must carry `X-Miyori-Request`; a present `Origin` must match the host or `MIYORI_ALLOWED_ORIGINS`. Bearer is an explicit credential and is exempt |
| M3 | `http_fetch` resolves the host, refuses any non-public answer (loopback, private, link-local, reserved, multicast, IPv4-mapped), re-checks every redirect, and pins the connection to the validated address while keeping SNI at the hostname; `MIYORI_FETCH_ALLOW` is the only bypass and matches the hostname exactly (no subdomains) |
| M4 | launch records the process start time; `stop()` refuses to signal when identity is missing or different. The verification-to-signal window is narrowed, not eliminated — see the docstring |
| M5 | `constraints.txt` pins the tested versions; README installs with `-c constraints.txt` |
| M6 | `.gitignore`: `auth.json`, `*.jsonl`, experiment `data/` directories |
| M7 | LibreChat image pinned by multi-arch digest |
| L2 | hub state JSON is escaped before it enters the `<script>` block |
| L3 | the tap refuses non-loopback binds without `--allow-public` |
| L4 | MCP servers start in the workspace, not `$HOME` |
| L5 | macOS claim corrected in README |
| L6 | literal container IP removed from the docs |

### 0.2 benchmark, scenarios A and B (2026-12-10)

Same model, same GPU, same prompt, `temperature=0.6`, `max_tokens=3072`, thinking off,
3 cold + 3 warm runs each, zero tool calls, VRAM unchanged at 20 218 MiB.

| Scenario | Mode | TTFT med | TTFT p95 | Total | Engine prefill | Decode tok/s | prompt | completion |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| A raw model | cold | 66.4 ms | 78.8 ms | 195.7 ms | 0.038 s | 752 | 81 | 98 |
| A raw model | warm | 25.4 ms | 35.7 ms | 152.8 ms | 0.000 s | 763 | 69 | 98 |
| B agent | cold | 2091.4 ms | 2144.6 ms | 2091.7 ms | 1.710 s | 473 | 13 854 | 116 |
| B agent | warm | 343.9 ms | 359.4 ms | 344.2 ms | 0.001 s | 535 | 13 834 | 113 |

Agent overhead versus raw: **+2025 ms cold** (×31.5) and **+318 ms warm** (×13.5), driven
almost entirely by a ~13.8k-token system prompt (instructions + `AGENTS.md` + the 60-skill
block). Warm runs pay no prefill (engine reuses a checkpoint) but still ~318 ms of loop
work. `cold` here means a cold prefix/KV cache, not an engine cold start.

Scenario C (LibreChat) was **not** run. The stated reason in earlier notes ("Docker is
not installed") turned out to be wrong: Docker 29.1.3 is running and hosts GPUStack. C is
blocked on **approval to run a container**, not on installation (see T-1.7). No UI
conclusion follows from A/B alone. Full report:
`benchmarks/0.2/ab-three-way.md`.

### MCP transport comparison (T-1.6, 2026-12-10)

Same hand-rolled MCP server, same tools and payloads: stdio via the repository client,
HTTP via a minimal JSON-RPC client.

| Metric | stdio | HTTP |
|---|---:|---:|
| cold init | 41.7 ms | 4.2 ms (warm server) |
| server boot | — | 72.8 ms |
| warm call median (20) | 0.044 ms | 0.462 ms |
| 16 KB payload | 0.221 ms | 0.591 ms |
| server RSS | 19.6 MiB | 20.2 MiB |
| cleanup after exit | ok | ok |

Both are sub-millisecond and irrelevant beside a 1.7–2.1 s model call, so latency does not
decide the transport. Trap: a naive HTTP server without `TCP_NODELAY` measured 42 ms per
call on loopback — a Nagle artifact, not a transport property.

Import-time checks: `agent.app`, `hub.app`, `models.registry` import without a
catalog, without `nvidia-smi` and without a GPU.

## 4. Not verified (honest list)

- **End-to-end request against a real model** from this tree: the backends live on a
  separate host and were not touched during extraction. This exact tree has not
  streamed a completion.
- **0.2 three-way benchmark:** harness exists, no run yet — there is no live engine
  on the machine where it was written.
- **`launch()` with a real engine**: needs `llama-server`/`vllm` and real weights.
- **MCP servers via `npx`**: needs Node and network access at first start.
- **systemd units**: written from the working deployment, not installed here.
- **Windows `shell` tool**: absent by design (bash).
- **LibreChat, LiteLLM**: never installed or run; their configuration templates are
  untested. OpenClaw is retired (ADR-0005) and sits in `archive/`.

## 5. Known rough edges

1. `agent/core.py` estimates prompt size by characters; a tool-heavy session can
   still hit the engine limit before the estimate does.
2. The hub stores benchmark history in SQLite without a schema version.
3. `traceproxy` defaults to a fixed port map (`run.sh`), which is a convenience,
   not a policy.
4. The OpenAI-compatible agent endpoint ignores `tools` in the incoming request: it
   always uses its own tool belt.
5. No rate limiting on any endpoint.
6. `_alive_windows` treats `ERROR_ACCESS_DENIED` as "alive": the pid exists but
   belongs to another account. That is deliberate and documented in the code.
7. Scenario C of the 0.2 benchmark is two numbers, not one: the agent leg from the
   tap and the UI leg from the browser. They must be read together.

## 6. Recent changes

| Date | Change | Evidence |
|---|---|---|
| 2026-12-11 | Security remediation before the first public push: CSRF header + Origin guard, SSRF destination pinning with redirect re-checks, process identity before stop, pinned dependencies and image digest, ignore rules, escaping and safe defaults | 102 passed, 4 skipped; 28 new tests in `tests/test_security_ssrf.py`, `test_csrf.py`, `test_process_identity.py`, `test_publication_hardening.py` |
| 2026-12-10 | **T-1.6 done:** MCP stdio 0.044 ms vs HTTP 0.462 ms per warm call; Naive HTTP without `TCP_NODELAY` measured 42 ms (Nagle artifact) | 20 warm calls each, 16 KB payloads, RSS, cleanup, shutdown behaviour; `snapshot/t16/` |
| 2026-12-10 | **T-1.7 analysis done:** Docker is already installed and running GPUStack; C is blocked on approval, not installation; DNAT bypasses ufw input policy | `docker 29.1.3`, compose 2.40.3, nft/iptables rules, ufw status |
| 2026-12-10 | **T-1.5 A+B done:** raw model vs agent measured on the rig; agent costs +2.0 s cold / +0.32 s warm TTFT, mostly a 13.8k-token system prompt | 3 cold + 3 warm per scenario, zero tool calls, VRAM unchanged; `snapshot/t15/` |
| 2026-12-10 | **T-1.4 done:** platform layer verified on Linux; `stop()` kills the whole tree in 0.2 s; external kill detected and pruned | 56 passed on Linux, 17/17 runtime checks, no leftover processes |
| 2026-12-10 | Zombie handling: `_proc_state()` treats `/proc/<pid>/stat` state `Z` as dead, `_reap()` collects our own child | 3 new tests; `stop()` no longer waits out the timeout on a reaped-but-lingering pid |
| 2026-12-10 | Windows PID probe no longer terminates the process; `stop()` made portable (`taskkill` on Windows, process groups on POSIX) | 14 new tests in `tests/test_registry_platform.py`; 56 passed |
| 2026-12-10 | Three-way benchmark harness for raw model / agent / LibreChat-with-tap, with cold/warm runs, VRAM sampling, median and p95 | `experiments/02-three-way/` outside the repo; `--check` runs, target run pending |
| 2026-12-10 | Architecture reconciliation of the two Miyori trees; 13 subsystems, 18 contradictions, 10 open questions | `ARCHITECTURE-RECONCILIATION.md` (outside the repo) |
| 2026-12-10 | Decisions D11–D15 recorded in `DECISIONS.md` | this pass |
