# CURRENT-STATE.md

**Version 0.1.0.** State of the public extraction, not a marketing page.

Last verified: 2026-12-12, Windows (Python 3.14, 154 passed / 4 skipped) and Linux `hardpro-llm` (Python 3.12.3, 151+ passed / 2 skipped).

**Repository state:** Active `main` branch tracking `https://github.com/sayomiyori/Miyori`. `.gitignore` excludes local secrets (`*.env`, `agent/mcp.json`, `auth.json`), model weights, SQLite files, and `.serena/`.

## 1. What works

| Area | State | Evidence |
|---|---|---|
| Agent loop with tool calls | works | runs in daily use on a local Qwen-class model; tool calls, streaming and step budget exercised |
| Tool belt (12 tools) | works | `shell`, file tools, `grep`, `http_fetch`, `web_search`, `model_list`, `gpu_status`, skills |
| MCP stdio + Streamable-HTTP client | works | JSON-RPC 2025-06-18; `stdio` and persistent `Streamable-HTTP` (`TCP_NODELAY=1`, `Mcp-Session-Id`, `${ENV_VAR}` header expansion, SSE + JSON parsing); `type: "image"` saved to `workspace/media/` |
| Skills index | works | `SKILL.md` front matter parsed, compact prompt block (`MIYORI_SKILL_PROMPT_LIMIT=30`, `MIYORI_SKILL_DESC_MAX=100`), body read on demand |
| Session store | works | SQLite WAL, sessions + messages + tool traces (`X-Miyori-Session-Id` reuse via `ensure_session`) |
| Model switchboard | works | `seppia` (`serve MODEL --vision --quant kv=...,vision=... --model-id`), `vllm`, `llama.cpp`, `external` (`health_path`); strict `GPU 0` + `GPU 2` (`GPU 1` untouched) |
| Process liveness and stop, cross-platform | works | POSIX and Windows paths split; verified on Windows (136 pass) and on Linux `hardpro-llm` (138 pass) |
| Context policy (512K) + FTS5 Vault | implemented | `context_limits` / `assert_fits` + `budget` clamp + non-silent two-tier overflow guard + clean-room SQLite FTS5 BM25 Context Vault (`agent/ctx_index.py`: `ctx_search`, `ctx_index`, `ctx_stats`, auto-externalizing `>16KB` tool payloads per owner/session, inspired by `mksglu/context-mode`) |
| Miyori Studio PWA (`web/`) + Multi-User Isolation | works | Next.js 15 + `@assistant-ui/react@0.15.40` PWA with Russian-first UI (`RU ↔ EN`), 10-section **Settings Center & Rudex Studio** (+6 starter workspace presets), interactive **Recharts + Mermaid** chat blocks, **Seppia Telemetry HUD** (docked left / free draggable + standalone `/?view=telemetry` & Prometheus `/metrics`), backend execution permissions (`auto`/`safe_read`/`no_shell`), `SKILL.md` manager, Temporary Chat (`ephemeral`), TTS/STT, and mobile-first single-row composer |
| Test suite | **158 tests** (154 pass / 4 skipped on Win) | `python -m pytest -q` + `python -m compileall -q` |
| License | Apache-2.0 | `LICENSE`, `NOTICE`, `pyproject.toml` |
| Three-way bench harness (0.2) | ready, **not run** | `raw` / `agent` / `tap` scenarios, VRAM sampling, p50/p95; lives outside the repo until the first commit |

## 2. What is not here

| Missing | Why it matters |
|---|---|
| `workspace/` content | user projects and skills stay private; the directory is created on first run |
| Web chat frontend (PWA) | **implemented (`web/`)** | Next.js 15 (`web/`, port `:8080` behind Gateway `:8775`), verified `npm run build` + live Chromium QA (`1440x900`, `768x1024`, `375x812`); `agent/ui.html` retained as zero-build fallback |
| Auth beyond Basic / Bearer | no per-user roles, no tokens per device, no audit trail |
| `mmproj-BF16.gguf` on `hardpro-llm` | **downloaded & verified** | 861 MiB `GGUF` at `/srv/models/weights/coding/Qwen4-35B-A3B-UD-IQ4_XS/mmproj-BF16.gguf`; live `seppia :8003` reports `input_modalities: ["text", "image"]` |
| `Obscura --slim` + FastMCP fleet | **running & verified** | All 6 containers `miyori-mcp-*` up on `127.0.0.1:9100..9105`; `Obscura` (`9` tools, `example.com` `399 ms`) + `docs`/`comfy`/`onec`/`media`/`shell` verified via `agent.mcp.McpServer` |
| Post-`T-1.9` `T-1.5` benchmark | **measured (2026-12-12)** | Prompt shrank **81.3 %** (`13,854 -> 2,588` tok; `3,562` tok with `Obscura`), cold TTFT `2,091 -> 723–734 ms` (**−65 %**), engine decode `653.8 tok/s` |
| Fallback UI (`agent/ui.html`) | **upgraded** | White + muted-red dual theme (`light` default + `dark` toggle), `assistant-ui` layout, `ThinkingBlock`, `ToolCallBand`, `.usage-line`, `512K` context meter; PWA spec in `docs/08-PWA-UI-SPEC.md` |
| Durable task queue | a turn lives inside one HTTP request; a restart loses an in-flight turn |
| Windows shell tool | `shell` uses `bash`; on Windows the agent loses that tool |

## 3. Verified on this extraction

Windows (Python 3.14, 2026-12-12):

```
python -m pytest -q                                                    -> 144 passed, 4 skipped
python -m compileall -q agent gateway models hub traceproxy bin        -> exit 0
docker compose -f config/mcp/docker-compose.yml config -q              -> exit 0
cd web && npm run build                                                -> exit 0 (314 kB First Load JS, dynamic /agent & /hub routes)
Live adversarial QA (:8775 gateway & :18080 direct Next.js proxy)      -> multi-step tool loop, merged assistant history & uploaded PNG reload without SQLite base64 bloat, XSS link block, Unslop mobile 375x812 dark check, 0 HTTP 4xx/5xx
```

Linux (`hardpro-llm`, Python 3.12.3, isolated `/tmp/miyori-verify-venv`, 2026-12-12):

```
python -m pytest -q                                                    -> 138 passed, 2 skipped in 2.96s
python -m compileall -q agent gateway models hub traceproxy bin        -> exit 0
MIYORI_MODELS_FILE=config/miyori/profiles.json bin/miyori-model.py check -> ok: true, problems: [] (verified against real /srv/models/seppia134 & GGUF)
Live GPU 0 (:8003 seppia 512K) & GPU 2 (:8188 ComfyUI /system_stats)   -> OK (GPU 1 remained untouched)
```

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

- **Live `seppia --vision <mmproj-BF16.gguf>` multimodal image completion on `GPU 0`:** deferred on purpose until `GPU 2` workflow configuration is completed (`mmproj-BF16.gguf` is already downloaded, `miyori-model check` passes with zero missing-projector warnings, and `seppia :8003` reports `input_modalities: ["text", "image"]`).
- **T-1.5 full OpenAI-route usage echoing:** `agent/app.py` `/v1/chat/completions` does not emit raw token counts directly in OpenAI SSE, so exact `prompt_tokens` and `engine decode tok/s` for `T-1.9` were verified against `seppia :8003` using the exact generated prompt and tool schemas (`benchmarks/0.2/t19-after-ab.md`).
- **MCP servers via `npx`**: needs Node and network access at first start.
- **systemd units**: written from the working deployment, not installed from this updated tree.
- **Windows `shell` tool**: absent by design (`bash`).
- **LibreChat, LiteLLM**: templates live in `config/`; custom Mobile-First PWA is planned as the primary frontend. OpenClaw is retired (`archive/`).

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
| 2026-12-12 | **T-6.3 Full Settings Center, Built-In Presets, Interactive Recharts/Mermaid Charts, Live Server Telemetry HUD + Standalone Page (`?view=telemetry`), Permissions/Skills CRUD & Mobile UI Overhaul:** added `agent/telemetry.py` (`seppia /v1/stats` + `nvidia-smi` + `/proc/stat` CPU/RAM/Disk + Prometheus `/agent/api/telemetry/prometheus`), backend permission modes (`auto`/`no_shell`/`safe_read`) + `disabled_tools` filtering, `/api/skills` CRUD, `/api/account/export` + isolated `DELETE /api/sessions`, ephemeral incognito mode, `ChartBlock` (`recharts` bar/line/area/pie/table + CSV) & lazy `MermaidBlock` (`mermaid`) in chat/Canvas, `TelemetryHud` (docked seppia panel + draggable floating HUD), `TelemetryView` standalone dashboard, 10-section 2-column `SettingsDialog` with 6 built-in starter presets (`web/src/lib/presets.ts`), and responsive `375px` mobile single-row composer | `pytest` (154 pass / 4 skip Win), `npm run build` exit 0, Desktop (`1366x860`) & Mobile (`375x812`) Browser QA PASS (0 console errors) |
| 2026-12-12 | **T-6.1 Miyori Studio Mobile-First PWA (`web/`) & Two-Tier Non-Silent Auto-Compression:** added Projects/Memories/Tone/Snapshots/Media backend endpoints (`agent/store.py`, `agent/core.py`, `agent/app.py`), two-tier explicit overflow compression (`MIYORI_AUTO_COMPACT_THRESHOLD=0.85`: Tier 1 tool-output masking -> Tier 2 5-section handoff + `compaction_snapshots` + deduplicated durable `memories`, keeping 524K rejection & index-0 KV prefix intact), and full Next.js 15 + `@assistant-ui/react` PWA (`web/`) | `pytest` (142 pass / 4 skip Win), `npm run build` exit 0, live browser QA behind Gateway `:18775` (`1440x900`, `768x1024`, `375x812`, light & dark) |
| 2026-12-12 | **Hardpro-llm Live Fleet, `mmproj-BF16.gguf`, Post-`T-1.9` `T-1.5` Benchmark & White/Muted-Red `agent/ui.html`:** deployed `origin/main` to `/home/hp_local_llm/miyori-repo`, downloaded `mmproj-BF16.gguf` (861 MiB), fixed Docker Hub `obscura` entrypoint & HTTPS Debian apt mirrors, brought up all 6 `127.0.0.1:9100..9105` MCP containers, ran post-`T-1.9` `T-1.5` (`-81.3%` prompt tokens, `-65%` cold TTFT, `653.8 tok/s` decode), upgraded `agent/ui.html` to white/muted-red dual theme, and wrote `docs/08-PWA-UI-SPEC.md` | `docker ps`, live `agent.mcp.McpServer` tool calls, `benchmarks/0.2/t19-after-ab.md`, browser QA (`1280x800` + `390x844` light/dark), `pytest` Win + Linux |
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
