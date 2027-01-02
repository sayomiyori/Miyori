# TASK-QUEUE.md

One bounded task at a time. A task is done when its check is demonstrated, not when
the code exists.

## Reliability review · 2027-01-02

Baseline `416b892`. Reproduce failures offline, then verify both rejected and successful requests.

| ID | Priority | Acceptance check |
|---|---|---|
| MY-01 | P1 | Reject in-band model errors, including errors after partial tool calls, across local, OpenAI and Anthropic streams. |
| MY-02 | P1 | Surface failed turns as errors on both streaming and JSON chat completions. |
| MY-03 | P1 | Keep the prior role on a failed launch and reject invalid role names before starting a model. |
| MY-04 | P1 | Validate the replacement command and working directory before evicting a running model. |
| MY-05 | P1 | Reject failed or empty benchmark streams and isolate malformed Hub targets. |
| MY-06 | P1 | Keep active HTTP uploads alive while enforcing the gateway idle timeout. |
| MY-07 | P1 | Preserve validated EIS filters and the check intent through clarification. |
| MY-08 | P2 | Keep glove size and athlete weight separate from the price ceiling. |
| MY-09 | P2 | Check the Studio build and reconcile the architecture and project inventory with the current tree. |

## M1 — Miyori Web (isolated fixtures only)

| Day | Verified on 2026-12-27 |
|---|---|
| 05 | Separate model and photo worker outages, working catalog and recovery without reload in desktop and mobile Chromium. See `tests/test_eis_status.py`. |
| 09 | Seven matching chat/card pairs. Missing size clarified, concurrent identities isolated, foreign source and write requests denied. See `tests/test_eis_catalog.py` and `tests/test_eis_mcp.py`. |
| 13 | First SHOP run scored rules 21/22 and local Llama 3.2 20/22. Corrected offline output and lost budgets. Same cases then scored 22/22 for both, including three model runs. See `tests/test_catalog_filters.py`. |
| 17 | Separate 2 s model and EIS delays traced by ID. An old request finished after its successor without replacing it. Verified Stop and reload in Chromium. See `tests/test_eis_catalog.py`. |

The [reader contract](docs/miyori-web-eis.md) describes the isolated configuration and the EIS prerequisites. Live employee access and stock calculations remain unverified.

## Studio workspace

| Task | Acceptance check |
|---|---|
| Model telemetry and turn progress | Verify model isolation, all reported GPUs, and step budgets through a long tool turn. |
| Media results | Verify one gallery result per upscale, uploads excluded, distinct result types, downloads and responsive layout with model guidance. |
| Per-model thinking mode | Expose `thinking_mode` (`toggle`/`always`/`none`) on `/api/models`, replace or hide the composer thinking toggle on always-thinking and non-thinking models, and send `reasoning_effort="none"` when thinking is off on toggleable OpenAI-compatible models. |
| Live decode streaming and chat declutter | Stream `assistant_delta` chunks with `requestAnimationFrame` reveal, emit `tool_prepare` with honest non-thinking progress labels, split inline `<think>` blocks, reset `doom_loop` after distinct mutations, recover when thinking exhausts `max_tokens`, move reasoning below the answer, declutter picker/HUD/footer, fix selection and screenshot paste dedup, and configure vLLM tool/reasoning parsers. |
| Studio UI hardening roadmap (Phases 1-5) | Completed all 5 phases: Phase 1 (`87d501c`, deadlocks/HUD/composer/attachments), Phase 2 (`07dfa6d`, TTS/slash/search/edit/confirmations), Phase 3 (`f936621`, GPU scaleX/idle canvas/reduced motion/popover Escape), Phase 4 (`7b7da8e`, WCAG 2.2 AA contrast/`--on-accent`/focus traps/OfficePreview/RU-EN i18n/pointer safety), Phase 5 (neutral non-arrow icons, zero arrow glyphs, zero underlines, `object-contain` user previews). Verified via `tsc`, `next build`, `pytest`, and live browser QA. |
| Backend command profiles and arrow-free fallback UI | Support `backend: "command"` and JSON loading checks in `models/registry.py` (with `agent/status_report.py` and `hub/app.py` parity and `tests/test_registry_command.py`), and remove remaining user-visible arrow glyphs from `config/miyori/profiles.json`, `agent/ui.html`, `hub/app.py`, and `agent/tools.py`. |
| Backend hardening roadmap (Phase 1) | Enforce non-admin `member` workspace sandbox and no-shell/MCP path containment, block `".."` usernames and purge devices/data on user delete, lock down `upsert_profile` over HTTP, harden Hub DOM XSS and `.xml` preview CSP sandbox, protect global `workspace/mcp` and `workspace/users`, and default FastMCP sidecars to `127.0.0.1` with `shell_srv` env scrubbing and `SSH_MODE` gate (`tests/test_backend_stage1_security.py`). |
| Backend hardening roadmap (Phase 2) | Harden gateway HTTP framing, proxy trust, Secure cookies and default security headers; bound `AuthRateLimiter` memory, isolate token buckets, revoke sessions on password rotation and enforce minimum length; close SSRF/path-traversal gaps in `security`, `providers`, `ctx_index`, `tools`, `observability`, `app`, and MCP sidecars (`media_srv`, `eis_srv`, `comfy_srv`); expand secret redaction in logs/approvals and scrub/bound library bundles (`tests/test_backend_stage2_security.py`). |
| Backend hardening roadmap (Phase 3) | Fix `/api/voice/turn` real `core.run_turn` wiring and ASR/TTS error handling; fix `import json`, syntax, and dotfile paths in all 6 remote SSH tools; lift 200-row compaction history cap, add `BEGIN IMMEDIATE` + `409` active-turn guard + explicit JSON truncation wrapper; fix OpenAI `gpt-5`/`o3`, Anthropic thinking/compaction, Gemini `2.5-pro`, parallel `tool_calls`, and explicit catalog errors; harden `_InlineThinkSplitter`, OCR error reporting, Cyrillic `memory_graph`, and `workflows`/`temporal_bridge` (`tests/test_backend_stage3_runtime.py`). |
| Backend hardening roadmap (Phase 4) | Roll back open SQLite transactions on pooled connection close and fix exact `ctx_index` session purge + Qdrant live-source filtering; offload blocking I/O in `core`/`devices`/`app` with `ONLINE_TTL_S`; close SSE `stream_open` memory leak and enforce streaming upload caps plus Office/ZIP/XML OOM guards; add stdio MCP auto-respawn and streaming SSE HTTP transport with URL validation, config locks in `providers`/`prompts`, atomic `skills` cache swap, and clamped tool timeouts (`tests/test_backend_stage4_concurrency.py`). |
| Backend hardening roadmap (Phase 5) | Enforce ADR-0009 GPU 1 exclusion across `profiles.json`, `registry`, `miyori-bg-worker`, and Hub UI; serialize concurrent `registry.launch()` with reentrant thread+file locking (`msvcrt` on Windows) and `expected_pid` cleanup; add StudioFlow 48-MP pre-SR downscale, pixel caps, strict 400 validation, `MIYORI_BG_REVISION`, and `qwen3-asr` port 8193 separation with external port collision detection; harden `onec_srv` chunked decoding/locks, `comfy_srv` explicit `image_path` error, `gateway` connection/idle/WS-drain limits, `traceproxy` shared client/body-cap/header-strip/tail-skip/refresh-lock, Windows `bash.exe`/`grep`/`ZoneInfo`/CSV/`shlex` fixes, `observability` 0600+50MiB rotation+bounded pool, Prometheus label escaping, and explicit `miyori-bench` env errors (`tests/test_backend_stage5_models_workers.py`). |
| Platform hardening roadmap v2 (Stages 1-5) | Completed all 5 stages (PRs #7 through #11): Stage 1 (member sandbox, CVE-2026-32625 case-insensitive secret masking, MCP Rug Pull SHA-256 digest & schema sanitization, untrusted tool output tags, HF 40-char SHA pinning + `local_files_only`); Stage 2 (PEP 621 `pyproject.toml`, cross-process `switch.lock` & wedged state, bg-worker GPU 0/1 exclusion & HTTP/1.1 framing, gateway drain/abort timeouts, async PBKDF2/media/`_TOOL_POOL`, bounded file/MCP reads); Stage 3 (Cyrillic token estimator + tool schema accounting, 4 compaction fixes, KV-cache prefix stability, `ctx_index` purge + SQLite WAL 64MB & 90-day retention, MCP sidecars & `traceproxy` hardening); Stage 4 (block-memoized streaming Markdown, per-message `useSyncExternalStore`, `content-visibility: auto`, `MorphOrb` pause, `next/dynamic` splitting, mobile SSE `sawTerminalEvent` reconnect + `visibilitychange`/`online`, cross-tab sync, collapsed `regularTools`, PWA 192/512 PNG icons, `/hub/` resilience); Stage 5 (security headers + `Cache-Control: no-store` + 600s `headersTimeout` + Grafana `sandbox`, WCAG 2.2 AA & IME guard, `review-animations` GPU/reduced-motion polish, `postcss >= 8.5.23` override, MCP requirements pinning & Docker `mem_limit`/`pids_limit`/`healthcheck`, `.gitguardian.yaml`, Lean dead-code/dedup/BOM cleanup). |
| Platform perfection roadmap v3 (Stages 1-5) | Completed all 5 stages (PRs #12 through #16): Stage 1 (Bearer `/v1/chat/completions` owner isolation, symlinked `SKILL.md` containment & async/locked git, deleted-user `device_pairings` purge & turn drain, secondary admin media/attachments, SQLite `0600` & loopback `AuthRateLimiter`); Stage 2 (Langfuse FK fix, Grafana fail-closed & zero outbound telemetry, MCP fleet Bearer auth & least-privilege env, `shell_srv`/`onec_srv`/`docs_srv`/`media_srv`/`eis_srv`/Comfy 36 MiB & HTTP 404 re-init); Stage 3 (`store.messages` tail, lossless 16 MiB `ctx_index` & `edit_file`, Jinja compaction role alternation, executable workflows/Temporal worker, full voice turn, `guarded_get` charset, `telemetry` guard, EIS filters & PPTX bullets); Stage 4 (arrow-free/underline-free `CatalogStatus`, `ArtifactDrawer` dirty guard, mic/ASR/TTS leak fixes, `ImageAnnotatorModal` RAM cap, `/compact` lock, `OfficePreview` roving tabindex, `MermaidBlock`, hidden-tab poll pause, `proxy.ts` `%` fix, `/agent/` delta streaming & WCAG 2.2 AA polish); Stage 5 (Registry HTTP lock/systemd `running`/`[N/A]` GPU parser/`{model:path}`, `/hub/` bench `usage.completion_tokens` & shared lock, GPU worker semaphores & BiRefNet fallback, `traceproxy` auth/status honesty, Lean cleanup & docs parity). |
| Platform hardening roadmap v4 (Stage 1: HAR-262) | Close P0 security gaps: `mcp-shell` root/glued-flag/workspace isolation, `member` MCP allowlist (`MIYORI_MEMBER_MCP_SERVERS`), per-backend `models/registry.py` HTTP `args` allowlist, fail-closed `traceproxy/aggregator.py` auth and `/v1/` passthrough, bounded `http_fetch`/gzip-bomb/HTMLParser, PDF/ZIP/Comfy/workflow/chat DoS limits, preview `ptok` CSP egress & `http_fetch` approval risk & untrusted MCP docs/media outputs & relative member attachments & EIS reader `auth_info_checked`, fail-closed MCP sidecars/retrieval chunked cap/loopback GPU workers & `miyori-device.py` bounded read/env scrub (`tests/test_roadmap_v4_stage1_security.py`). |
| Platform hardening roadmap v4 (Stage 2: HAR-261) | Backend performance and SQLite efficiency: eliminate redundant `estimate_tokens`/`json.dumps(schema)` passes in `agent/core.py` `run_turn`, eliminate O(N²) tool-argument concatenation in `core.py`/`providers.py`, pool `httpx.AsyncClient`/`httpx.Client` across `core`/`providers`/`ctx_index`/`hub` with clean lifespan shutdown, skip `ctx_chunk_vec`/FTS5 scans when BM25-only and store float32 `vec_blob` with indexed `ctx_vec_scope`, add 8 missing SQLite indexes plus single-query `resolve_auth_user` in `store.py`, consolidate `memory_graph`/`devices`/`workflows`/`ctx_index` onto `store._con()` with indexed `*_cf` columns, and offload blocking sync work in `hub/app.py`, `compact_session`, `api_delete_user`, and `api_mcp_catalog*` (`tests/test_roadmap_v4_stage2_backend_perf.py`). |
| Platform hardening roadmap v4 (Stage 3: HAR-260) | Frontend bundle, RAF streaming and component decomposition: remove `@assistant-ui/react`, fix `useSmoothStream` RAF self-cancellation, isolate `liveStream`/telemetry in Zustand `useRuntimeStore` with 250 ms HUD throttling and RAF-batched SSE deltas, split `HoloProgressBar`/`MorphOrb`/`McpWidgetRenderer`/`MermaidBlock`/`TelemetryHud`/`ApprovalDialog`/`LoginView` with `next/dynamic` plus `optimizePackageImports`, break boot and session waterfalls (`Promise.all` + lazy Memory/Create/Settings tabs), extract `useChatStream`, slim `ChatViewProps` via Zustand selectors, and decompose `SettingsDialog` into modular tab components (`tests/test_roadmap_v4_stage3_frontend_perf.py`). |
| Platform hardening roadmap v4 (Stage 4: HAR-259) | UI/UX state machines, custom dark theme, 375px mobile responsiveness and WCAG 2.2 AA: clear stale session messages with loading/retry UI, session-scoped `compactingSid`, preserve attachments in `onSendNow`, abort active SSE on `/agent/` thread switch, guard `ArtifactDrawer` read errors/races/saves/tab-unmount and competing `Escape` handlers, show Regenerate on failed empty replies, isolate `CreateStudioView` mode state and `Ask Agent` guard, sync `ProvidersTab` `agentMode`/`useOrchestrator`, compute custom theme `isDark` from `customBg` luminance, fix 375px clipping/overflows, eliminate all `unslop-anything` noticeable findings, enforce focus rings, 24px touch targets, `PptxViewer`/`SpreadsheetViewer` a11y, `TelemetryHud` layering, and form `autoComplete`/Enter submit (`tests/test_roadmap_v4_stage4_uiux_a11y.py`). |
| Platform hardening roadmap v4 (Stage 5: HAR-258) | Supply chain pinning, pytest isolation, Modern Python and deduplication: guard `bin/miyori-bench.py` default `miyori.env` load and add root `tests/conftest.py` env isolation, pin all `"latest"` dependencies in `web/package.json` and all 10 Docker images by `@sha256` digest plus hash-pinned pip lockfiles for MCP/retrieval, remove runtime `npx -y` from `config/mcp/servers.json`, add `THREAT-MODEL.md`, configure PEP 735 `[dependency-groups]`/`[tool.ruff]`/`[tool.ty.environment]` in `pyproject.toml`, fix all 8 critical ruff issues (including Python 3.11 f-string syntax), and consolidate `nvidia-smi`, `infer_thinking_mode`, and loopback helpers into stdlib-only `models/gpu_info.py` and `models/net_utils.py` (`tests/test_roadmap_v4_stage5_supply_chain_hygiene.py`). |

- **CPU background removal after CUDA isolation** · completed 2026-12-24. A systemd drop-in applies `CUDA_VISIBLE_DEVICES=-1` for the CPU worker. BiRefNet CPU weights use FP32. Six worker tests passed, and a live request returned an RGBA PNG while the media router stayed ready.

## Order of work (updated 2026-12-16)

| # | Task | Status / Why it is here |
|---|---|---|
| 1 | ~~**T-1.4** Linux verification~~ | **done 2026-12-10** — 56 passed on Linux, 17/17 runtime checks; fixed `/proc` zombie reaping |
| 2 | ~~**T-1.5** 0.2 benchmark (A+B + post-T-1.9)~~ | **done 2026-12-12** — A+B (`benchmarks/0.2/ab-three-way.md`) + post-`T-1.9` (`benchmarks/0.2/t19-after-ab.md`); LibreChat Scenario C closed by `ADR-0010` |
| 3 | ~~**T-1.6** MCP transport comparison~~ | **done 2026-12-10** — stdio 0.044 ms vs HTTP 0.462 ms; `Streamable-HTTP` adopted in `ADR-0009` |
| 4 | ~~**T-1.7** Docker readiness analysis~~ | **done 2026-12-10** — Docker verified on rig; `127.0.0.1` loopback binding rule enforced |
| 5 | ~~**T-1.1** End-to-end run from this tree~~ | **done 2026-12-11** — `agent -> seppia` streamed and executed tool call (`write_file`) |
| 6 | ~~**T-1.8** Engine configuration of record~~ | **done 2026-12-11** — `seppia v0.6.4 cu134`, `UD-IQ4_XS` + `DFlash2`, `kv=seal2`, 512K (`:8003`) |
| 7 | ~~**T-3.3** Decouple `models.registry` from fastapi~~ | **done 2026-12-11** — lazy `models/__init__.py` exports (`tests/test_models_import.py`) |
| 8 | ~~**T-1.9** Core speed, native `GPU 0` Vision, `GPU 1` exclusion, HTTP MCP (`T-3.4`), UI CSRF fixes~~ | **done 2026-12-12** — 136 Win / 138 Linux pass; live `seppia :8003` + 6 `miyori-mcp-*` containers verified |
| 9 | ~~**T-6.1**–**T-6.3** Miyori Studio PWA (`web/`), FTS5 Vault, Auth Isolation, Telemetry HUD, Settings Center~~ | **done 2026-12-12** — `web/` built and QA-verified; 154 Win pass / 4 skip |
| 10 | ~~**T-1.10** Unified `PROJECT-MAP.md` & `ADR-0010` reconciliation~~ | **done 2026-12-13** — single source of truth across code, docs, and the reference installation (`155 Win / 157 Linux` verified) |
| 11 | ~~**T-1.2** Rig `miyori-*` systemd cutover & `web/` deploy~~ | **done 2026-12-15** — `miyori-{agent,hub,web,gateway}.service` `enabled` & `active` (`Linger=yes`, `ExecStartPre=miyori-model.py check`), full physical host reboot (`2026-12-15 11:00:49`) auto-recovery verified (`5/5` MCP `probe_ok=True`, `:8003/:8180/:8775/:18935` `200`, `GPU 1` untouched at `4 MiB`) |
| 12 | ~~**T-1.3** Context policy against `seppia`~~ | **done 2026-12-13** — live `:9444` `512K` refusal (`context_exceeds_model_limit`) + live `:8003` (`512K`) & `:8013` (`1M`) engine parity (`MATCH=True`) verified |
| 13 | ~~**T-1.11** `GPU 2` Media Router (`mcp-comfy`) & `seppia` Stock vs `SC117` eval~~ | **done 2026-12-13** — `mcp-comfy :9102` wired to unified `GPU 2` `media_router :8180` + container UID/GID `1000:1000` (`f59008d`, `6ad03b6`), live media eval (`flux2-klein` `2.95 s`, `pulse2x` `0.39 s`, `minimax-h3` `22.08 s`, `z-image-turbo` `7.77 s` warm, `wan2.2-a14b` `47.19 s`, `/api/media/generate` `200`, `daily` restored) + `GPU 0` `Stock` (`628.6 tok/s`, `5/5`) vs `SC117` (`647.0 tok/s`, `5/5`, `benchmarks/0.2/t111-comparative-eval.md`); **Phase 1 complete** |
| 14 | ~~**T-2.1** & **T-2.2** Durable turn state, startup recovery & clean cancellation~~ | **done 2026-12-13** (`328f211`) — SQLite `turns` table, lifespan `interrupted` recovery + `await cancel_all_active_turns()`, synthetic tool-pair responses on mid-batch cancel, `POST /api/turns/{id}/cancel`, `anyio.CancelScope(shield=True)` ASGI disconnect handling, PWA `AbortController` + cancel propagation |
| 15 | ~~**T-3.1** Interactive per-tool approval flow~~ | **done 2026-12-13** (`e14ee6a`) — `permission_mode="ask"`, `classify_tool_risk`, secret-redacted `args_preview`, `GET /api/approvals`, `POST /api/approvals/{id}`, fail-closed timeout/deny/cancel, `ApprovalDialog.tsx` + `SettingsDialog` `"ask"` card |
| 16 | ~~**T-3.2** MCP health probes, circuit breaker & redacted call logs~~ | **done 2026-12-14** (`0aba1a9` + Settings UI) — `McpServer.health_probe()`, transport-only circuit breaker (`closed`/`open`/`half_open` with epoch guard), per-`rid` stdio waiter demux, 200-entry redacted call log, `/api/mcp/{status,logs,reset}`, and Studio Settings `Tools` tab MCP Health panel (`Probe`, admin `Reset`, `Call log`) |
| 17 | ~~**T-4.2** Benchmark CLI & `CreateStudioView` GPU 2 Media Router upgrade~~ | **done 2026-12-13** — `bin/miyori-bench.py` (`raw`/`agent`/`mcp`/`all`, median + p95 JSON/MD report, `--fail-regression-pct` exit code `2`) + `CreateStudioView.tsx` updated for `GPU 2 · Media Router :8180` (`image`/`video`/`upscale`, `ROUTER_MODELS` presets, `frames`, `2x`/`4x`) |
| 18 | ~~**T-2.3** Durable SQLite workflows & bounded subagent pool (`Phase 2`)~~ | **done 2026-12-15 (`ADR-0011`)** — `agent/workflows.py` (`workflows`, `workflow_steps`, `recover_interrupted_workflows()`, `resume_workflow()`, `BoundedSubagentPool` in `_run_subagent_loop`, `/api/workflows*`) |
| 19 | ~~**T-3.7** Hardened MCP Docker sandboxing & git/subtree skills versioning (`Phase 3`)~~ | **done 2026-12-15 (`ADR-0011`)** — `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, `tmpfs` in `config/mcp/docker-compose.yml`; git commit history, rollback & `git subtree` in `agent/skills.py`, `bin/miyori-skills.py`, `/api/skills/{history,rollback}` |
| 20 | ~~**T-6.4** Typed declarative MCP Apps widgets (`Phase 6`)~~ | **done 2026-12-15 (`ADR-0011`)** — `validate_mcp_widget` / `extract_mcp_widgets` (`agent/mcp.py`) + `McpWidgetRenderer.tsx` in `ChatView.tsx` (zero model JS/HTML) |
| 21 | ~~**T-7.1** Hybrid vector+BM25 retrieval & SQLite Temporal Knowledge Graph (`Phase 7`)~~ | **done 2026-12-15 (`ADR-0011`)** — `ctx_chunk_vec` RRF + optional reranker (`agent/ctx_index.py`) & `agent/memory_graph.py` (`kg_entities`, `kg_facts`, `as_of`, `memory_graph_add`/`memory_graph_query`, `/api/memory/graph*`) |
| 22 | ~~**T-6.5** Global Signature 3D Hologram Companion (`web/`)~~ | **done 2026-12-15** — upgraded `MorphOrb` (`HoloProgressBar.tsx`), created `GlobalHoloCompanion.tsx` (sidebar stage + global header/Zen pill + mobile bottom-sheet / desktop popover), added Hero orbs in `ChatView.tsx` & `LoginView.tsx`; `tsc` + `next build` + `240 pytest` passed (live desktop/mobile browser visual QA pending) |
| 23 | ~~**T-6.6** Role/account & per-model system prompts, inline image fix & Skills/Plugins/MCP library import~~ | **done 2026-12-16** — `team`/`member` vs `engineering` + 11 per-model prompt adapters & server/user overrides (`agent/prompts.py`, `/api/prompts*`), inline `/agent/api/workspace/file` & `/agent/api/projects/*/file` image rendering (`web/`), multiline YAML + plugin packs (`agent/skills.py`, `/api/plugins*`), live MCP catalog toggle (`/api/mcp/catalog*`), and `bin/miyori-library-import.py` deployed live to the reference installation (`160` skills, `17` plugin packs, `134` `DESIGN.md` brand systems, `20` MCP catalog connectors, `272 Win / 274 Linux` pass) |
| 25 | ~~**T-2.4** Long-Horizon Session Resilience~~ | **done 2026-12-16** — 4-tier compaction cascade (persistent Tier 1 observation masking, `usage.prompt_tokens` calibration, Tier 3 pinned SQLite `session_state`, Tier 4 reactive overflow fallback, `api:` model support), pair-safe `store.history(limit=200)` window, effort-linked step budget (`16/48/96/160`), soft warning at `max_steps - 2`, & UI `Continue` flow (`tests/test_long_horizon_resilience.py`, `281 passed, 4 skipped`) |
| 26 | ~~SSE keepalive heartbeat for long tool calls~~ | **done 2026-12-17** — added `SSE_KEEPALIVE_S = 15.0` (`: keepalive\n\n`) in `/api/chat` and `/v1/chat/completions` SSE streams (`agent/app.py`) + unit tests in `tests/test_turns_durable_cancel.py` (`293 passed, 4 skipped`, Linux `10 passed`, `compileall` ok); verified live on the reference installation through `the Studio deploymentagent/api/chat` (`1`-clip `70.93s` / `4` keepalives and `4`-clip sequential `minimax-h3-full` `269.18s` / `16` keepalives, `GPU 1` untouched) |

*(Pre-`ADR-0005`/`ADR-0010` freeze rule on UI/transport decisions retired after `T-1.5`, `T-1.6`, `ADR-0009`, and `T-6.1`–`T-6.3` shipped.)*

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

## T-1.5 — 0.2 benchmark *(A+B done 2026-12-10, post-T-1.9 done 2026-12-12, LibreChat C closed by ADR-0010)*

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

## T-1.5C — 0.2 scenario C: agent through LibreChat *(superseded by ADR-0010 — 2026-12-13)*

LibreChat is retired as the primary UI in favor of Miyori Studio (`web/`, `T-6.1`–`T-6.3`). The harness in `experiments/02-three-way/` remains available if any OpenAI-compatible client overhead is re-measured against `web/`.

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
LibreChat (127.0.0.1:8080) -> agent (127.0.0.1:9444) -> seppia (127.0.0.1:8003)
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

## T-1.2 — Rig `miyori-*` systemd cutover & `web/` deploy *(done 2026-12-13; physical reboot deferred)*

Verified the agent, hub, web and gateway units on a Linux test installation.

## T-1.3 — Context policy against a real engine *(done 2026-12-13)*

Verified live `POST :9444/v1/chat/completions` refusal (`context_exceeds_model_limit` on `512K`), live `:8003` `512K` parity (`524288 == 524288`), and temporary live `:8013` `1M` engine boot (`qwen4-35b-a3b-1m`, `max_model_len=1048576`, `MATCH=True`), then stopped `:8013` cleanly and restored `:8003`.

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
cd "$MODEL_DIR"
CUDA_VISIBLE_DEVICES=0 ./bin/seppia serve \
  --drafter dflash2 --drafter-path "$DRAFTER_PATH" \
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
GET http://127.0.0.1:8003/v1/models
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

## Open Queue & Maintainer Ops

### Next engineering backlog

| # | Task | Notes |
|---|---|---|
| ~~T-1.11~~ | `GPU 2` Media Router (`mcp-comfy`) & `seppia` Stock vs `SC117` eval | **done 2026-12-13** — `benchmarks/0.2/t111-comparative-eval.md` (`flux2-klein`/`pulse2x`/`minimax-h3`/`z-image-turbo`/`wan2.2-a14b` live via `:9102 -> :8180`, `Stock` vs `SC117` `5/5` tool-calling + Vision on `GPU 0`, opt-in `qwen4-35b-a3b-sc117` profile) |
| T-2.1 | ~~Durable turn state~~ | **done 2026-12-13 (`328f211`)** — SQLite `turns` table, terminal immutability, startup `"interrupted"` recovery (lightweight local engine ahead of Temporal multi-turn workflows) |
| T-2.2 | ~~Cancellation across reconnects~~ | **done 2026-12-13 (`328f211`)** — cooperative `cancel_turn`, `anyio.CancelScope(shield=True)` disconnect cleanup, synthetic tool replies, and frontend cancel propagation |
| T-3.1 | ~~Interactive per-tool approval UI~~ | **done 2026-12-13 (`e14ee6a`)** — `permission_mode="ask"`, `classify_tool_risk`, `/api/approvals*`, `ApprovalDialog.tsx` + `SettingsDialog` `"ask"` card |
| T-3.2 | ~~MCP registry with health~~ | **done 2026-12-14 (`0aba1a9` + UI)** — `health_probe()`, transport-only circuit breaker, secret-redacted 200-entry call log, `/api/mcp/{status,logs,reset}`, Settings MCP Health UI (`Probe`, `Reset`, `Call log`) |
| T-3.4 | Streamable-HTTP MCP client | **done 2026-12-12 (`T-1.9`, `ADR-0009`)** |
| T-3.5 | Vision behind the agent | **done 2026-12-13 (`ADR-0009`)** — `seppia --vision` (`auto`) + `mmproj-BF16.gguf` verified live (`16x16` PNG -> `'red'` in `116.0 ms`, `+0 MiB` GPU 0 VRAM) |
| T-3.6 | ~~Review lane through `ask_model` / `agent/providers.py`~~ | **done 2026-12-15** — `ask_model("review"|"api:..."|<profile>)` routes via `providers.py` (`review_model` + `POST /api/providers/review` + Settings selector), enforces `assert_fits` 524K, explicit error if unconfigured; `/v1/chat/completions` `stream_options.include_usage` |
| T-4.1 | ~~Full Observability (OTel + Grafana + telemetry)~~ | **done 2026-12-15** — W3C `traceparent` across web/proxy/agent/MCP, `turns` trace/TTFT/decode columns, redacted `MIYORI_TURN_LOG` + async `MIYORI_OTLP_ENDPOINT`, `>3%` decode regression alert in Prometheus + `TelemetryView.tsx`, and `config/grafana/miyori-observability.json` |
| T-4.2 | ~~Benchmark CLI~~ | **done 2026-12-13** — `bin/miyori-bench.py` (`--mode raw|agent|mcp|all`, median + p95 JSON/MD report, `--baseline` + `--fail-regression-pct` exit code `2`) |
| T-5.1 | ~~Device agent~~ | **done 2026-12-15** — `agent/devices.py` + `bin/miyori-device.py` over outbound HTTP long-polling (`httpx`, zero extra deps), SHA-256 tokens, pairing codes, strict `--root` sandbox, and `device_exec` |
| T-6.1–T-6.3 | Miyori Studio PWA (`web/`) | **done 2026-12-12** — Next.js 15 + `@assistant-ui/react`, RU/EN, Rudex Studio, Recharts/Mermaid, Telemetry HUD, FTS5 Vault, multi-user auth isolation |
| Phase 7 / 10 | ~~`ctx_chunk_meta` line/page citations, `memories.category` & image `variants`~~ | **done 2026-12-15** — sibling `ctx_chunk_meta` table (`ctx_search` citations), typed `memories.category` + UI filters, `variants: 1..4` (`seed + i`) in `comfy_srv.py`, `/api/media/generate`, and `CreateStudioView.tsx` |

### Open Phases & Deferred Complex Upgrades (to finish in dedicated sprints)

*(Lean native baselines for Phases 2/3/4/6/7 are live under `ADR-0011`; the heavier services and remaining roadmap phases below remain queued so nothing is forgotten.)*

| # | Item | Scope / Trigger to Build |
|---|---|---|
| **T-8.1** | ~~**Phase 8: Document Intelligence & OCR**~~ | **done 2026-12-16** — `agent/doc_ingest.py` (`--- Page N ---` PDF/DOCX/PPTX/XLSX/image ingestion, `MIYORI_DOC_PARSER_URL` MinerU/Docling adapter, `MIYORI_OCR_URL` PaddleOCR + `seppia` Vision-OCR fallback), `doc_ingest` tool + `ctx_index` rich-doc routing, `POST /api/docs/ingest`, `docs_srv.py` `doc_parse`/`doc_ocr`, 300-page scan citation test (`tests/test_doc_ingest_phase8.py`) |
| **T-9.1** | ~~**Phase 9: Real-time Voice & Audio**~~ | **done 2026-12-16** — `agent/voice.py` (`MIYORI_ASR_BASE`/`MIYORI_TTS_BASE` + `split_sentences` + latency metrics), `/api/voice/{status,transcribe,speak,turn}` routed through `core.run_turn`, opt-in `qwen3-asr`/`qwen3-tts` profiles, frontend `MediaRecorder`/server-TTS + barge-in + `MorphOrb` reactivity (`tests/test_voice_phase9.py`) |
| **U-1** | ~~**Temporal Server (`ADR-0008` scale-up)**~~ | **done 2026-12-16** — `agent/temporal_bridge.py` (`MiyoriWorkflow` + `run_miyori_step`, lazy `temporalio` SDK), `bin/miyori-temporal-worker.py`, `/api/workflows/temporal/status` & `/api/workflows/{wf_id}/temporal/{start,status,cancel}`, `config/temporal/docker-compose.yml` (`127.0.0.1:7233/:8233`, SQLite `/data/temporal.db`) (`tests/test_u1_temporal.py`) |
| **U-2** | ~~**ToolHive / microVM MCP Isolation**~~ | **done 2026-12-16** — `gVisor` (`runsc` for bridge sidecars + `runsc-host` `--network=host` for `mcp-comfy`/`mcp-media`, `6/6` MCP containers running in `4.19.0-gvisor` with `probe_ok=True`), `McpServer` `sandbox="gvisor"\|"docker"\|"toolhive"` (`thv v0.80.0` `run` -> Streamable-HTTP proxy -> `thv rm` lifecycle verified live with `python:3.12-slim`), `_safe_stdio_environ` host-secret scrubbing, `GET /api/mcp/sandbox`, plus `examples/systemd/miyori-temporal-worker.service` (`tests/test_u2_mcp_sandbox_and_worker_unit.py`) |
| **U-3** | ~~**Dedicated Qdrant + Local Embed/Rerank Service**~~ | **done 2026-12-16** — `agent/ctx_index.py` Qdrant REST backend (`MIYORI_QDRANT_URL`/`MIYORI_QDRANT_COLLECTION`, owner-isolated filters, RRF + `ctx_chunk_meta` citations, purge, SQLite fallback) + `config/retrieval/` (`qdrant/qdrant:v1.13.4` `:6333/:6334` + CPU-only FastEmbed/Rerank `:9110`, loopback-only, zero GPU VRAM) (`tests/test_u3_qdrant_retrieval.py`) |
| **U-4** | ~~**Langfuse Prompt & Eval Platform**~~ | **done 2026-12-16** — `agent/observability.py` (`build_langfuse_batch`, `/api/public/ingestion` async export, `langfuse_score`, `langfuse_get_prompt`), `/api/observability/langfuse*` routes in `agent/app.py`, `config/langfuse/` (`langfuse/langfuse:2.95.11` + `postgres:16-alpine` on `127.0.0.1:3002`), plus `bin/miyori-reindex.py` Qdrant backfill (`tests/test_u4_langfuse_and_reindex.py`) |
| **U-5** | ~~**Multi-stream Serving (`vLLM` on `GPU 0`)**~~ | **done 2026-12-16** — hardened `models/registry.py` (`vllm` per-profile `bin`/`chat_template`/`max_num_seqs`, `XDG_RUNTIME_DIR` for `systemd_unit`, post-eviction VRAM drain polling, profile `env`), added opt-in `qwen3.5-9b-vllm` (`:8043`, 262K, `max_num_seqs=16`) & `systemd_unit` on `qwen4-35b-a3b` in `config/miyori/profiles.json`, and benchmarked live `GPU 0` `seppia` vs `vLLM` (`1/4/8` streams: `vLLM` `649.7 tok/s` `@8`, `0` errors, `130.4 ms` max TTFT vs `seppia` `3/8` `503` errors; `benchmarks/0.2/u5-vllm-multistream.md`, `tests/test_u5_vllm_multistream.py`) |

## Open questions

1. ~~`agent/ui.html` vs external client~~ — **resolved 2026-12-13 (`ADR-0010`)**: `web/` (Miyori Studio PWA) is the primary UI; `agent/ui.html` is the zero-build fallback; `config/librechat/` is historical/optional.
2. ~~Should `traceproxy` stay a separate opt-in process, or become a gateway middleware flag?~~ — **resolved 2026-12-15 (`ADR-0003`)**: `traceproxy` stays a separate opt-in process outside the direct hot path (`client -> gateway -> agent -> seppia`).
3. ~~`GPU 0` `Stock` vs `SC117` / `vLLM`?~~ — **resolved 2026-12-15**: `Stock UD-IQ4_XS` (`qwen4-35b-a3b`) remains the `GPU 0` default, `qwen4-35b-a3b-sc117` stays opt-in in `profiles.json`, and `vLLM` is deferred until multi-stream concurrency demands it.
4. ~~MCP transport (`ADR-0004`)~~ — **resolved 2026-12-12 (`ADR-0009`)**: persistent `Streamable-HTTP` (`Obscura --slim` + FastMCP fleet on `127.0.0.1`) is the primary transport alongside `stdio`.

Resolved: the copyright holder question is closed — `Sayomi` stays, with no legal name in public files.
