# TASK-QUEUE.md

One bounded task at a time. A task is done when its check is demonstrated, not when
the code exists.

## Order of work (2026-12-10)

| # | Task | Why it is here |
|---|---|---|
| 1 | ~~**T-1.4** Linux verification~~ **done 2026-12-10** | 56 passed on Linux, 17/17 runtime checks; found and fixed zombie handling |
| 2 | **T-1.5** finish 0.2: A+B done, **C unblocked** | numbers for the loop cost; the container side is now in-tree and loopback-pinned |
| 3 | ~~**T-1.6** MCP transport comparison~~ **done 2026-12-10** | stdio 0.044 ms/call vs HTTP 0.46 ms/call; both negligible next to a 2 s model call |
| 4 | T-1.2 systemd verification | reboot story: services must come back unaided |
| 5 | T-1.1 end-to-end run from this tree | may be closed by T-1.5 if scenario B passes |
| 6 | T-1.3 context policy against a real engine | platform and engine must agree on the ceiling |
| 7 | ~~**T-1.7** Docker readiness analysis~~ **done 2026-12-10** | Docker is already installed; the open question is approval, not installation |
| 8 | ~~**T-1.9** Core speed, native `GPU 0` Vision, `GPU 1` exclusion, HTTP MCP (`T-3.4`), UI CSRF fixes~~ **done 2026-12-12** | 136 Win / 138 Linux pass; real `seppia` flags verified, live QA (`/hub/`, `/agent/`, MCP, `seppia :8003`) |

Rule for this stretch: no UI decision, no transport decision, no new subsystem until
the two measurements above exist.

## T-1.4 — Linux verification of the platform layer *(done 2026-12-10)*

**Result.** Linux host, Python 3.12.3, isolated venv in `/tmp`; repo copied as-is.

```
pytest -q                 -> 56 passed, 2 skipped   (the two skips are the Windows-only probes)
runtime checks            -> 17/17 passed, exit 0
```

Runtime evidence, in order:

1. `launch(wait=False)` started a stub engine: `pid=636059 pgid=636059`, `_alive` true,
   two child processes visible in the same process group, `state.json` recorded the model.
2. First `stop()` returned in **0.20 s**: parent and both children gone, process group
   empty, `state.json` cleared.
3. Second `stop()` returned `stopped: false`, raised nothing.
4. External `SIGKILL` of the group: `_alive` false within 0.8 s, `running()` pruned the
   record to `{}`.
5. No leftover `stub-engine.sh` / `sleep` processes.

**Defect found by this task.** `_alive_posix` used only `os.kill(pid, 0)`, which
succeeds for a **zombie**: the process is dead but not yet reaped. Consequences:
`stop()` waited the full 10 s + 5 s on an already-dead process before returning, and
`running()` never pruned a record whose process died while its parent was still alive.

**Fix.** `_proc_state()` reads the state letter from `/proc/<pid>/stat`; `'Z'` means
dead. `_reap()` collects our own child with `waitpid(WNOHANG)` after termination
(no-op on Windows). Two unit tests and one integration test cover it.

**Lesson.** A mock proves dispatch, not reaping. The zombie window is why this task
had to run on a real kernel.

## T-1.5 — 0.2 three-way benchmark *(A+B done 2026-12-10, C blocked)*

**Why.** The UI question must be answered with numbers: how much does our own loop
cost, and how much does an external UI add on top.

**Done: A and B.** Same model, GPU, prompt, `temperature=0.6` (the agent's fixed
value), `max_tokens=3072`, thinking off, 3 cold + 3 warm, zero tool calls, VRAM
unchanged at 20 218 MiB.

| Scenario | Mode | TTFT med | Total | Engine prefill | Decode tok/s | prompt |
|---|---|---:|---:|---:|---:|---:|
| A raw | cold | 66.4 ms | 195.7 ms | 0.038 s | 752 | 81 |
| A raw | warm | 25.4 ms | 152.8 ms | 0.000 s | 763 | 69 |
| B agent | cold | 2091.4 ms | 2091.7 ms | 1.710 s | 473 | 13 854 |
| B agent | warm | 343.9 ms | 344.2 ms | 0.001 s | 535 | 13 834 |

Overhead: **+2025 ms cold**, **+318 ms warm**, almost all of it a ~13.8k-token system
prompt. `cold` = cold prefix/KV cache, not an engine cold start. Full report with raw
JSON: `benchmarks/0.2/ab-three-way.md`.

**Remaining: C.** Agent through LibreChat as a client. Blocked: Docker is not installed
on the rig and installing it is not approved. Before that, T-1.7 analysis.

**Done when.** C exists in the same table and the report says whether the difference is
inside the noise band. The UI decision is taken only after that.

**Out of scope.** Judging answer quality, parallel load, and the effect of other GPU
workloads. Those are separate measurements with their own reports.

## T-1.5C — 0.2 scenario C: agent through LibreChat *(baseline, not a gate — 2026-12-11)*

**What changed twice.** First the container side stopped being a proposal: the stack is
one file, it resolves under `docker compose config -q`, and it obeys T-1.7 on both counts
that mattered — the image is pinned by digest, and every published port is bound to
`127.0.0.1` (a bare `'8080:3080'` DNATs before ufw's filter and is reachable from the
LAN). Then ADR-0005 decided the UI outright, so this task no longer chooses anything.

**Why it still runs.** Two numbers that a future change is compared against: the agent
leg through the tap, and the UI overhead on top of it. Without a recorded baseline,
"the UI feels slower" is an opinion.

**Run, in order.**

1. `cp config/librechat/.env.example config/librechat/.env`, fill it, `chmod 600`.
2. `cd config/librechat && docker compose up -d --build`; wait for the `api` healthcheck.
3. LibreChat's `Miyori Local` endpoint points at the gateway/agent (`MIYORI_BASE`), with
   the tap in front of the agent so both legs are timestamped in one place.
4. First time only: `python experiments/02-three-way/ui_bench.py --login` — the browser
   session is saved to `auth.json` (ignored by git).
5. One command for the run itself:

   ```bash
   AGENT=http://127.0.0.1:9444 UI=http://127.0.0.1:8080 RUNS=3 \
     ./experiments/02-three-way/run-c.sh
   ```

   It preflights both ports, starts `tap.py`, runs the agent leg through the tap, runs
   the browser leg against LibreChat, and writes `benchmarks/0.3/c-<date>.md` plus the
   two raw JSONs and the tap log next to it. The same prompt string feeds both legs and
   is recorded in the JSON.
6. Read two numbers per run, never one: the **agent leg** from the tap, and the **UI
   overhead** (browser TTFT minus tap TTFT). The gap is the UI cost.

**Done when.** `benchmarks/0.3/` holds a dated report with both legs and the overhead
median, produced by `run-c.sh` rather than typed by hand.

**Do not** widen the port bindings to read the UI from another machine — tunnel in, or
reach it through the gateway on `:8775`.

## T-1.7 — Docker readiness analysis *(analysis done 2026-12-10, nothing changed)*

**Finding that changes the picture.** Docker is **already installed and running** on the
rig: 29.1.3 with Compose 2.40.3, cgroup v2, overlayfs, and the GPUStack container on
`127.0.0.1:18935`. The earlier note "no Docker on the host" was wrong. Scenario C is
blocked on **approval**, not on installation.

**Network risk, confirmed by inspection.** Docker installs its own nftables/iptables
chains and DNATs in `nat PREROUTING` before ufw's filter, so `-p 0.0.0.0:PORT:PORT`
bypasses the ufw "deny incoming" policy entirely. The existing GPUStack mapping is the
correct pattern: `-d 127.0.0.1/32 ... DNAT 172.17.x.x:80`.

**Rules for any future container:** publish on `127.0.0.1` only; no `--network host`;
verify with `ss -ltnp` and a probe from another host; phone access only over the existing
WireGuard.

**Also observed, not changed:** ufw now allows 8003, 8095 and 8013 from the whole local
LAN subnet in addition to the VPN. That widening predates this task and needs an
explicit decision.

Full checklist: kept privately by the maintainer (network rules, rollback, container policy);
the summary lives in this task entry.

## T-1.6 — MCP transport comparison (Q3) *(done 2026-12-10)*

**Result.** One hand-rolled MCP server, two transports, identical tools and payloads.
stdio measured with the repository client; HTTP with a minimal JSON-RPC client (we have
no HTTP client yet, so that number is an optimistic lower bound).

| Metric | stdio | HTTP |
|---|---:|---:|
| cold init (spawn + initialize + tools/list) | 41.7 ms | 4.2 ms (warm server) |
| server boot | — | 72.8 ms |
| first call | 0.3 ms | 0.6 ms |
| warm call median (20) | **0.044 ms** | **0.462 ms** |
| warm p95 | 0.069 ms | 0.569 ms |
| 16 KB payload | 0.221 ms | 0.591 ms |
| fresh connection per call | — | 1.4 ms |
| server RSS | 19.6 MiB | 20.2 MiB |
| cleanup after client exit | process gone | process gone |
| call after shutdown | 0.0 ms, `McpError` | 0.3 ms, `ConnectError` |

**Reading.** stdio is ~10x cheaper per call, but both are sub-millisecond and irrelevant
next to a 1.7–2.1 s model call. HTTP pays one 73 ms boot per service and 1.4 ms per fresh
connection, so a client must reuse connections. Memory is the same: the server process
dominates, not the transport. Both fail fast and clean up.

**Trap found.** A naive HTTP server without `TCP_NODELAY` measured **42 ms per call** on
loopback — pure Nagle/delayed-ACK artifact. Anyone comparing transports without fixing
that would wrongly conclude HTTP is 100x slower. Any HTTP MCP server we ship must set it.

**Decision input:** transport cost is not a differentiator at this scale. The choice should
be made on operational grounds (remote servers, auth, process lifetime), not on latency.
ADR-0004 stays until that decision is written.

## T-1.1 — End-to-end run against a real model from this tree *(done 2026-12-11)*

**Result.** The chain works, measured from this tree, on the bench:

```
LibreChat (127.0.0.1:8080) -> agent (127.0.0.1:9444) -> seppia (192.168.88.202:8003)
```

Evidence, in order:

1. `GET :9444/healthz` -> `{"ok":true,"model":"qwen4-35b-a3b"}`.
2. `GET :9444/v1/models` -> `miyori-agent`, `miyori_host_report`.
3. Streaming `POST :9444/v1/chat/completions` answered `"The workspace root is empty"` —
   the model had called `list_dir` on an empty workspace.
4. A second turn asked for `write_file`; the agent wrote
   `workspace/notes.md` (20 bytes, `hello from the agent`) and answered
   `Done — notes.md contains exactly "hello from the agent"`. **One tool call executed,
   on disk, not in the transcript.**
5. `GET :8080/api/models` lists `"Miyori Agent": ["miyori-agent","miyori_host_report"]`
   fetched live from the agent through LibreChat's custom endpoint.

**Defect found on the way.** `MIYORI_MODEL_BASE` must not carry `/v1`: the agent appends
`/v1/chat/completions` itself, so `.../8003/v1` produced
`no route for POST /v1/v1/chat/completions`. `config/miyori/miyori.env.example` had it
wrong and now says so in a comment. The engine answers `max_model_len: 524288` — which is
also the input for T-1.3.

**Still open in this task:** the numbers (TTFT, prefill, decode) are not recorded here;
`run-c.sh` produces them and T-1.5C is the run that writes them down.

## T-1.2 — systemd verification

Install the three units from `examples/systemd/`, reboot, verify `/healthz` on 9443
and 9444 and chat through 8775 without any manual step.

**Done when.** A reboot is survivable with no shell commands.

## T-1.3 — Context policy against a real engine

Send a request whose prompt plus `max_tokens` exceeds the profile ceiling. Expect
`context_exceeds_model_limit` from the platform. Then raise the ceiling and confirm
the engine agrees (`max_model_len` in `/v1/models`).

**Done when.** Platform and engine report the same ceiling for two profiles (512K and
1M).

## T-3.3 — Decouple `models.registry` from fastapi *(done 2026-12-11)*

**Why.** `models/__init__.py` imported both `api` and `registry`, so `from models import
registry` — the CLI, `agent/tools.py`, `agent/core.py`, `agent/status_report.py` and
three test files — needed FastAPI installed even when no HTTP server was involved.

**Fix.** `models/__init__.py` resolves `api` and `registry` lazily through `__getattr__`
and `importlib`; `__dir__` still lists both. Asking for `models.registry` imports the
registry only.

**Evidence.** `tests/test_models_import.py` runs a subprocess that imports
`models.registry` and asserts `'fastapi' in sys.modules` is `False`; two more tests pin
the attribute resolution and the AttributeError for an unknown name.

```
python -m pytest -q tests/test_models_import.py   -> 3 passed
python -m pytest -q                              -> 111 passed, 4 skipped
```

## T-1.8 — Engine configuration of record *(done 2026-12-11)*

**Result.** The engine of record is **seppia v0.6.4 `cu134`**, stock `UD-IQ4_XS` with the
`DFlash2` drafter, `kv=seal2`, engram table on the host, 512K profile. Taken from
[`sayomiyori/qwen4-35b-a3b-lab`](https://github.com/sayomiyori/qwen4-35b-a3b-lab),
`docs/seppia-512k-tuning.md`, which measured it:

```
cd /srv/models/weights/seppia
CUDA_VISIBLE_DEVICES=0 ./bin/seppia serve \
  --drafter dflash2 --drafter-path /srv/models/weights/coding/dflash2-radix \
  --quant kv=seal2 --embed-host --ctx 524288 \
  --host 0.0.0.0 --port 8003
```

Lab numbers for this line: **640.9 tok/s** short code, **541.2** on the 10.8K-token
B-tree, **7,688 tok/s** prefill at 100K, TTFT 66 ms, 20.6 GiB VRAM at 262K and 512K.
`DFlash2` stays — `--drafter mtp` acceptance on this checkpoint is **0.01**, i.e. slower
than plain decode. `--profile`, `--draft-tokens` and `--min-confidence` are already at
the ceiling, which is why the profile carries no such flags.

**Live confirmation from the rig, 2026-12-11:**

```
GET http://192.168.88.202:8003/v1/models
{"object":"list","data":[{"id":"qwen4-35b-a3b","owned_by":"seppia",
  "max_model_len":524288,"input_modalities":["text"]}]}
```

**What changed in the tree.** `models/registry.py` gained a `seppia` backend
(`_cmd_seppia`, `_binary_for`, `cwd` support, `MIYORI_SEPPIA_BIN`), because the engine is
the one thing the switchboard has to be able to start. `config/miyori/profiles.json`
declares `qwen4-35b-a3b` (512K, `autostart: true`) and `qwen4-35b-a3b-1m` (opt-in, same
card, `seal2` only — 1M on `int8` KV crashes during generation).

**Known gaps.** Vision is not declared: the lab does not claim vision for this
checkpoint, and `qwen-vl-media` had no verified weights. The media sidecar has no model
until one is picked. `qwen4-host-report` and other old entries are gone with D17.

**Evidence.**

```
python -m pytest -q      -> 116 passed, 4 skipped   (5 new in tests/test_registry_seppia.py)
miyori-model check        -> on the rig: no problems; on this Windows box: names the
                             Linux paths and the missing binary instead of pretending
```

## Next

| # | Task | Notes |
|---|---|---|
| T-2.1 | Durable turn state | a restart must not leave a session "working" |
| T-2.2 | Cancellation across reconnects | client disconnect should stop the loop, not orphan it |
| T-3.1 | Per-tool permissions | read-only / write / dangerous, with approval — now the *only* approval surface, since LibreChat has none (ADR-0005) |
| T-3.2 | MCP registry with health | today: a flat JSON file, no timers, no log |
| T-3.4 | Streamable-HTTP MCP client | **covered by T-1.9** (implemented in `agent/mcp.py`, `bin/sync-mcp.sh`, and `127.0.0.1` ports in `config/mcp/docker-compose.yml` per ADR-0009) |
| T-3.5 | Vision behind the agent | **moved to `GPU 0` (2026-12-12, ADR-0009)**: `qwen-vl-27b` removed so `GPU 1` (website assistant) stays untouched; `qwen4-35b-a3b` on `GPU 0` uses native `seppia --mmproj` (`vision=int8` in Pinned Host RAM, `+0 MiB` permanent VRAM) once `mmproj-BF16.gguf` is downloaded on the rig |
| T-3.6 | Review lane through `ask_model` | the tool is registered from the catalog; needs a `qwen4-review` profile with a live LiteLLM key to be more than a shape |
| T-1.8 | Engine configuration of record | **done 2026-12-11** — seppia v0.6.4 cu134, stock UD-IQ4_XS + DFlash2, kv=seal2, 512K, port 8003; lab 640.9 tok/s; live `max_model_len: 524288` |
| T-4.1 | Prometheus metrics | requests, tokens, TTFT, tool latency, VRAM |
| T-4.2 | Benchmark CLI | one command, dated report, median + p95 — `run-c.sh` + `report_c.py` are the first half of it |
| T-5.1 | Device agent | outbound connection, pairing, capability manifest |
| T-6.1 | Mobile-First PWA UI (`assistant-ui` + dual white/muted-red theme) + Explicit Auto-Compress | **done 2026-12-12** — Next.js 15 + `@assistant-ui/react@0.15.40` PWA in `web/` (`light` warm `#FAF9F7` + muted-red `#B24C4A` default, `dark` `#121011`, Projects, Explicit Memory, Settings, `Create Media` GPU 2, `512K ContextMeter`, manual `/compact`), backed by two-tier non-silent overflow compression |
| T-6.2 | Russian UI, Rudex Studio, Thinking+Effort vs Settings Demeanor, Multi-User Auth Isolation, Antigravity Local/Remote Projects, Project Builder Preview/ZIP & Multi-API Orchestrator | **done 2026-12-12** — full RU localization (`RU ↔ EN`), Rudex 16 themes + 4 UI styles + Canvas/Annotator + `/build` server workspace + signed CSP HTML preview + `.zip` download, per-user PBKDF2 + HttpOnly cookie ownership isolation, `agent/providers.py` (`openai`/`anthropic`/`gemini`/`openrouter`/custom) + `delegate_to_local_agent` orchestrator, plus clean-room Apache-2.0 SQLite FTS5 BM25 Context Vault (`agent/ctx_index.py`, inspired by `mksglu/context-mode`); verified with `pytest` (149 pass Win / Linux CI), `next build`, remote `hardpro-llm` folder check, and full Browser QA |
| T-6.3 | 10-Section Settings Center, Built-In Presets, Recharts + Mermaid Chat Charts, Live Seppia Telemetry HUD + Standalone Monitor (`/?view=telemetry`), Permissions/Skills CRUD & Mobile Overhaul | **done 2026-12-12** — `agent/telemetry.py` (JSON + Prometheus `/metrics`), backend `permission_mode` (`auto`/`no_shell`/`safe_read`) + `disabled_tools`, `ephemeral` chat, `/api/skills` CRUD, `/api/account/export` + `DELETE /api/sessions`, Recharts (`bar`/`line`/`area`/`pie`/`table` + CSV) & strict Mermaid inline visuals, `TelemetryHud` (docked left & free-draggable floating), `TelemetryView` standalone dashboard, 6 starter workspace presets, TTS/STT, and `375x812` mobile single-row composer; verified with `pytest` (154 pass / 4 skip Win), `next build`, and Desktop/Mobile Browser QA |

## T-1.9 — Core speed, native `GPU 0` Vision, `GPU 1` exclusion, HTTP MCP, and UI CSRF fixes *(done 2026-12-12)*

**Scope.** Keep `GPU 0` exclusive to `seppia` (`Qwen4-35B-A3B` positional `MODEL`, `--vision <mmproj>`, `--quant kv=seal2,vision=int8`, `--model-id`), leave `GPU 1` completely untouched for the external website assistant, keep `GPU 2` for `ComfyUI`, restore `seppia` speed (`enable_thinking: false`, `budget` clamping, compact skill index), add `streamable-http` MCP support (`Obscura --slim` + FastMCP fleet on `127.0.0.1`), and fix `X-Miyori-Request` / `seppia` handling in `agent/ui.html`, `hub/app.py`, `bin/miyori-model.py`, `agent/status_report.py`, and Windows `gateway/gateway.py`.

**Verified.** `pytest -q` (136 passed / 4 skipped on Windows Python 3.14; 138 passed / 2 skipped on `hardpro-llm` Linux Python 3.12.3), `compileall`, `docker compose -f config/mcp/docker-compose.yml config -q`, live `miyori-model check` on `hardpro-llm` against `/srv/models/seppia134/bin/seppia` and real GGUF weights, and live local gateway QA + Chromium browser inspection of `/hub/` and `/agent/`.

## Open questions

1. ~~`agent/ui.html` vs the external client~~ — **resolved 2026-12-11** (ADR-0005):
   LibreChat is the UI; `ui.html` stays as the zero-build fallback served by the agent
   when the stack is down.
2. Should `traceproxy` stay a separate process, or become a middleware flag inside
   the gateway (one less port to watch)?
3. Default engine: llama.cpp only, or ship vLLM profiles enabled?
4. After the transport measurement (T-1.6), ADR-0004 is either confirmed or
   superseded — it is not amended in place. ADR-0005 sharpened it: with the UI out of
   the MCP path, the agent is the only consumer left (T-3.4).

Resolved: the copyright holder question is closed — `Sayomi` stays, with no legal name
in public files.
