# CURRENT-STATE.md

**Version 0.1.0.** Single live status of `sayomiyori/Miyori` and `hardpro-llm`, not a marketing page.

Last verified:
- **Windows (`E:\Work\Miyori`, Python 3.14.8, 2026-12-15):** `213 passed, 4 skipped` (33 test files), `compileall` exit 0, `cd web && npx tsc --noEmit --incremental false && npm run build` exit 0, Playwright Chromium QA across updated Studio screens (`0` console errors).
- **Linux (`hardpro-llm`, Python 3.12.3, `~/miyori-repo/.venv`, 2026-12-15):** `215 passed, 2 skipped` at `15b61b5` (`33e8301` synced), `compileall` exit 0, `web/.next` built, `miyori-mcp-comfy` rebuilt, `MIYORI_TURN_LOG` (`turns.jsonl`, `0600`) & `MIYORI_BASELINE_DECODE_TPS=440` + `review_model=qwen4-35b-a3b` live, and full physical reboot (`2026-12-15 11:00:49`) auto-recovery verified (`T-1.2`, `O-1`, `O-2` closed).
- **Live rig snapshot (`hardpro-llm`, verified 2026-12-13):** `miyori-{agent,hub,web,gateway}.service` all `enabled` + `active` (`Linger=yes`, `ExecStartPre=miyori-model.py check`); `seppia v0.6.4 cu135` live on `GPU 0 :8003` with Vision + `512K`/`1M` parity (`T-1.3`) + `Stock` vs `SC117` `5/5` eval (`T-1.11` done); `GPU 2` `media_router :8180` live (`daily` + `comfy` auto-switch); `GPU 1` untouched at `4 MiB`; all 6 `miyori-mcp-*` containers up on `127.0.0.1:9100..9105` under host-aligned UID/GID `1000:1000`.

**Repository state:** Active `main` branch tracking `https://github.com/sayomiyori/Miyori`. `.gitignore` excludes local secrets (`*.env`, `agent/mcp.json`, `auth.json`), model weights, SQLite files, `.venv/`, `web/.next/`, and `.serena/`.

---

## 1. What works

| Area | State | Evidence |
|---|---|---|
| Agent loop with durable turns & approvals | works | FastAPI loop (`agent/core.py`, `agent/app.py`), SQLite `turns` table + startup recovery (`T-2.1`), `cancel_turn` + ASGI disconnect shield (`T-2.2`), `permission_mode="ask"` + `/api/approvals*` (`T-3.1`), OpenAI shim, external orchestrator |
| Tool belt (15 built-in tools) | works | `shell`, file tools, `grep`, `http_fetch` (SSRF pinned), `web_search`, `model_list`, `gpu_status`, `skill_list`, `skill_read`, `ctx_search`, `ctx_index`, `ctx_stats`, plus `delegate_to_local_agent` / `ask_model` |
| MCP `stdio` + `Streamable-HTTP` & health | works | JSON-RPC `2025-06-18`; persistent `Streamable-HTTP` (`TCP_NODELAY=1`, `Mcp-Session-Id`), per-`rid` stdio demux, `health_probe()`, transport-only circuit breaker, secret-redacted 200-entry call log (`/api/mcp/{status,logs,reset}`, `T-3.2`) |
| Skills index & CRUD | works | `SKILL.md` front matter parsed, compact prompt block (`MIYORI_SKILL_PROMPT_LIMIT=30`, `MIYORI_SKILL_DESC_MAX=100`), `/api/skills` CRUD (`T-6.3`) |
| Session store & multi-user auth | works | SQLite WAL (`agent/store.py`), per-user PBKDF2 + `HttpOnly` cookie ownership isolation, `ephemeral` mode, account export, `X-Miyori-Session-Id` reuse |
| Model switchboard | works | `models/registry.py`: `seppia` (`MODEL`, `--vision`, `--quant kv=...,vision=...`, `--model-id`), `vllm`, `llama.cpp`, `external` (`health_path`); strict `GPU 0` + `GPU 2` (`GPU 1` untouched, `ADR-0009`) |
| Process liveness and stop | works | POSIX `/proc` zombie-safe (`_alive_posix` + `_reap`) and Windows `FILETIME` + `taskkill` (`_alive_windows`), tested on both platforms |
| Context policy (`512K`) + FTS5 Vault | works | `assert_fits` 524,288 ceiling + opt-outable two-tier non-silent compaction (`0.85` threshold) + clean-room SQLite FTS5 BM25 Context Vault (`agent/ctx_index.py`, auto-externalizing `>16KB` tool payloads) |
| Miyori Studio PWA (`web/`) | works | Next.js 15 + `@assistant-ui/react@0.15.40` (`web/`): RU/EN UI, `ApprovalDialog` (`ask` mode), GPU 2 Media Router Studio (`image`/`video`/`upscale`), 10-section Settings Center & Rudex Studio, Recharts + Mermaid, Telemetry HUD + `/?view=telemetry`, Projects preview/ZIP, mobile `375px` |
| Live Telemetry, Prometheus & Bench CLI | works | `agent/telemetry.py` (`seppia /v1/stats` + `nvidia-smi` + `/proc/stat` + Prometheus `/metrics`) + `bin/miyori-bench.py` (`T-4.2`: `raw`/`agent`/`mcp`/`all`, median/p95 JSON+MD, `--fail-regression-pct`) |
| Test suite & compile check | **217 tests** (`213 passed, 4 skipped` Win; `215 passed, 2 skipped` Linux) | `python -m pytest -q` + `python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp` + `cd web && npx tsc --noEmit --incremental false` |
| 0.2 & T-1.11 Benchmarks | measured | `experiments/02-three-way/` + live evals in `benchmarks/0.2/ab-three-way.md`, `mcp-transport.md`, `t19-after-ab.md`, and `t111-comparative-eval.md` |
| License | Apache-2.0 | `LICENSE`, `NOTICE`, `pyproject.toml` |

---

## 2. Live `hardpro-llm` Snapshot (verified 2026-12-13)

- **Host:** `hardpro-llm` (`Ubuntu 24.04.5 LTS`, kernel `6.8.0-151-generic`, EPYC 7543, bare-metal BAR1 P2P `OK` 6/6 GPU pairs).
- **GPU 0 (`20,321–20,379 / 24,576 MiB`):** `/srv/models/seppia134/bin/seppia` (`seppia v0.6.4`, CUDA toolkit `13.5`) via `hardpro-seppia-brain.service`, serving Stock `qwen4-35b-a3b` (`UD-IQ4_XS` + `dflash2`, `kv=seal2`, `--embed-host`, `--ctx 524288`, `0.0.0.0:8003`; opt-in `qwen4-35b-a3b-sc117` in `profiles.json`). `seppia --vision` defaults to `auto` (`mmproj-BF16.gguf` `861 MiB` in Host RAM, `+0 MiB` VRAM). Live `T-1.11` comparative eval (`2026-12-13`): `Stock` (`37.3 ms` warm TTFT, `628.6 tok/s`, **`5/5`** agent tool+Vision tasks in `6.16 s`) vs `SC117` (`37.3 ms` warm TTFT, `647.0 tok/s`, **`5/5`** tasks in `6.07 s`).
- **GPU 1 (`4 / 24,576 MiB`):** Idle; excluded/untouched by Miyori (`ADR-0009`).
- **GPU 2 (`17,060 / 24,576 MiB` used in `daily`):** Unified `media_router` (`hardpro-media-router.service` on `127.0.0.1:8180`, `always_on_healthy: true`) orchestrating `hardpro-media-tela :8181` (`minimax-h3`, `relayvsr`), `hardpro-media-edserver :8182` (`flux2-klein`), `hardpro-media-upscaler :8183` (`pulse2x` resident + on-demand 2D upscalers), and on-demand `hardpro-media-comfyui :8199` (`z-image-turbo`, `wan2.2-a14b`/`5b`, `artegra-v6`). Declared as `comfyui` external (`:8180 /health`) in `config/miyori/profiles.json`.
- **Docker:** All 6 `miyori-mcp-*` containers bind strictly to `127.0.0.1:9100..9105` (`config/mcp/docker-compose.yml`, Python sidecars aligned to `1000:1000` + `HOME=/tmp` for writable `/out` and `/workspace`); `hardpro-gpustack-pilot` (`v2.3.1`) up on `127.0.0.1:18935`. `mcp-comfy :9102` drives `:8180` with `gen_image`, `gen_video`, `upscale_image`, `comfy_status`, `comfy_workflows`; `mcp-media :9104` verifies images/video via `seppia :8003` (`media_probe` `HTTP 200`, `analyze_image` `633.1 ms`, `analyze_video`).
- **Systemd cutover (`T-1.2` done 2026-12-13):** `miyori-agent.service` (`:9444`, with `ExecStartPre=miyori-model.py check`), `miyori-hub.service` (`:9443`), `miyori-web.service` (`:8080`), and `miyori-gateway.service` (`LAN :8775`) are all `enabled` and `active` (`Linger=yes`), serving out of `~/miyori-repo` with `config/miyori/miyori.env` (`chmod 600`) and `agent/mcp.json`. Protected legacy units (`hardpro-openwebui :8765` for `hardpro-mobile-webui`, `hardpro-catalog :8767`, `hardpro-widget :8766`, `hardpro-seppia-brain :8003`, `hardpro-3d-factory :8188`, `hardpro-trace :9090`, reverse SSH tunnels) remain active and untouched.

---

## 3. Genuine Open Gaps (not yet implemented or deployed)

| Gap | Status / Why it matters |
|---|---|
| Full host reboot test (`T-1.2` tail) | User systemd cutover (`Linger=yes`, all 4 `miyori-*` units `enabled` + `active`, restart verified) is live; physical box reboot deferred to maintenance window |
| Temporal / ToolHive / OTel / T-5.1 | SQLite durable turns (`T-2.1`), clean cancel (`T-2.2`), interactive approvals (`T-3.1`), MCP health/CB (`T-3.2`), and `bin/miyori-bench.py` (`T-4.2`) are shipped; Temporal multi-worker durability, ToolHive sandboxing, OTel/Langfuse/Grafana (`T-4.1`), and device agents (`T-5.1`) remain open |
| Per-device tokens & full audit trail | Multi-user PBKDF2 + `HttpOnly` cookie isolation works (`T-6.2`) and redacted MCP call logs exist (`T-3.2`), while per-device pairing/tokens and immutable audit logging wait for Phase 5 / Phase 10 |
| Windows `shell` tool | `shell` uses `bash`; absent on Windows by design |
| `workspace/` content | Private user projects/skills stay outside git; created on first run |

---

## 4. Verified Evidence Log

**Windows (`D:\Programming\Miyori`, Python 3.14.0, 2026-12-14):**

```
python -m pytest -q                                                    -> 204 passed, 4 skipped
python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp -> exit 0
cd web && npx tsc --noEmit --incremental false                         -> exit 0
```

**Windows `web/` & compose (2026-12-12, `3dc5c6e`):**

```
docker compose -f config/mcp/docker-compose.yml config -q              -> exit 0
cd web && npm run build                                                -> exit 0
Desktop (1366x860) & Mobile (375x812) Browser QA                       -> PASS (0 console errors)
```

**Linux (`hardpro-llm`, Python 3.12.3, `~/miyori-repo/.venv`, 2026-12-14):**

```
python -m pytest -q                                                    -> 206 passed, 2 skipped (at aa4920b)
python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp -> exit 0
cd web && npm run build                                                -> exit 0 (Route /: 425 kB)
bin/miyori-bench.py --mode all --runs 2 --warmup 1 --no-write          -> raw 16.32ms / agent 79.5ms / mcp 0.97ms
```

**Linux (`hardpro-llm`, Python 3.12.3, `~/miyori-repo/.venv`, 2026-12-13 baseline log):**

```
python -m pytest -q                                                    -> 182 passed, 2 skipped (at 0aba1a9)
python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp -> exit 0
docker compose -f config/mcp/docker-compose.yml config -q              -> exit 0
MIYORI_MODELS_FILE=config/miyori/profiles.json bin/miyori-model.py check -> ok: true, problems: []
T-1.2 cutover (miyori-{agent,hub,web,gateway}.service)                 -> all 4 enabled + active; /healthz, :8080, :8775, /api/telemetry, /prometheus 200 OK; restart OK
POST :8003/v1/chat/completions (16x16 red PNG, enable_thinking=false)  -> HTTP 200 in 116.0ms, 'red', GPU 0 VRAM 20225–20337 MiB (+0 MiB)
T-1.3 (512K live :9444 refusal + live :8003 512K & :8013 1M parity)    -> context_exceeds_model_limit raised; 524288 == 524288 & 1048576 == 1048576 (MATCH=True)
3dc5c6e MermaidBlock browser QA (light -> Hardcore Dev -> Чистый фокус) -> PASS (SVG preserved, 0 console/post-login HTTP errors)
mcp-comfy :9102 -> media_router :8180 live eval (f59008d, 6ad03b6)     -> flux2-klein 2.948s, pulse2x 0.386s, minimax-h3 22.079s (H.264+AAC), z-image-turbo 7.767s warm, wan2.2-a14b 47.189s, /api/media/generate HTTP 200, daily restored
T-1.11 Stock vs SC117 live agent eval (GPU 0 :8003 + :9444)            -> Stock 628.6 tok/s & 5/5 (6159.5ms); SC117 647.0 tok/s & 5/5 (6067.4ms); GPU 1 untouched (4 MiB)
```

### Security remediation (`D16`, 2026-12-11)

- `hub/app.py`: removed undefined `CATALOG_TOKEN` branch and hard-coded target; credentials read from `api_key_env`.
- `agent/security.py`: Basic-auth mutating requests require `X-Miyori-Request` + `Origin` check; `http_fetch` enforces DNS resolution check + redirect re-validation + IP pinning with `MIYORI_FETCH_ALLOW` exact-host allowlist.
- `models/registry.py`: launch records process start time; `stop()` checks identity before signalling.
- `constraints.txt`, `.gitignore`, HTML script escaping, tap loopback default, workspace cwd for MCP servers.

### 0.2 Benchmark Summary (`benchmarks/0.2/`)

- **Pre-`T-1.9` (`T-1.5` A vs B, 2026-12-10):** Raw `seppia` (`66.4 ms` cold / `25.4 ms` warm TTFT, `752`/`763 tok/s`) vs Agent B₀ (`2,091.4 ms` cold / `343.9 ms` warm TTFT, `13,854` prompt tokens).
- **Post-`T-1.9` (`benchmarks/0.2/t19-after-ab.md`, 2026-12-12):** Compacting the skill block + `enable_thinking=false` + `Obscura --slim` (`9` tools, `+974 tok`) cut prompt size by **81.3 %** (`13,854 -> 2,588` tok; `3,562` tok with Obscura), cold TTFT by **−65 %** (`2,091 -> 723–734 ms`), and restored engine decode to **653.8 tok/s**.
- **MCP Transport (`T-1.6`, 2026-12-10):** `stdio` `0.044 ms` vs `Streamable-HTTP` (`TCP_NODELAY=1`) `0.462 ms` median warm call (naive HTTP without `TCP_NODELAY` hit `42 ms` Nagle artifact).

---

## 5. Not verified & Known Rough Edges

### Not verified
- **`tela-full` (`minimax-h3-fast` / `seedvr2`) & other on-demand 2D upscalers (`dat2`/`kandinsky-sr`/`artegra-dehalo`):** Router wiring is tested and `daily` + `comfy` (`z-image-turbo`, `wan2.2-a14b`) ran live end-to-end; `tela-full` and creative upscalers were not separately benchmarked via MCP in `T-1.11`.
- **Container image digests & SpaceWeb reverse tunnels:** both `h4ckf0r0day/obscura` (`mcp-browser`, `sha256:75d13c94...`) and `ghcr.io/berriai/litellm` (`sha256:929120fe...`) are digest-pinned (`O-3` closed). `O-1`, `O-2`, `T-1.2` physical reboot (`2026-12-15 11:00:49`), and all 4 SpaceWeb reverse tunnels (`hardpro-mobile-webui`, `hardpro-ai-control-link`, `hardpro-stage-link`, `hardpro-onec-link`) are verified `active`.

### Known rough edges
1. `agent/core.py` estimates prompt tokens by characters (`MIYORI_CHARS_PER_TOKEN`); a tool-heavy turn can still hit engine capacity before the heuristic does.
2. ~~`hub/app.py` SQLite schema versioning~~ — **resolved 2026-12-14:** `PRAGMA user_version = 1` + `_DB_LOCK` initialization guard (`HUB_SCHEMA_VERSION`).
3. ~~`traceproxy` fixed port map~~ — **resolved 2026-12-14:** default map updated for `:8003`/`9003`, decode speed excludes TTFT, strict `404` on unknown model (`aggregator.py`), raw passthrough preserves upstream errors (`502`).
4. The OpenAI-compatible agent endpoint (`/v1/chat/completions`) uses its own tool belt rather than caller-supplied `tools` (**usage / `stream_options.include_usage` resolved 2026-12-15**).
5. ~~No rate limiting on endpoints~~ — **resolved 2026-12-14:** `AuthRateLimiter` sliding-window brute-force limiter (`429` + `Retry-After`) protects login, Basic, Bearer, and Prometheus routes in both `agent` and `hub`, with sanitized loopback `X-Forwarded-For` forwarding from `gateway` and `web/src/lib/proxy.ts`.
6. `_alive_windows` treats `ERROR_ACCESS_DENIED` as "alive" (deliberate).

---

## 6. Recent changes

| Date | Change | Evidence |
|---|---|---|
| 2026-12-15 | **OpenCode / API presets, `/grafana` gateway & Observability stack (`config/observability/`):** added `opencode` (`https://opencode.ai/zen/v1`), `opencode-go`, `mistral`, `together`, `fireworks`, `perplexity`, `qwen`, `zhipu`, and `ollama` presets to `agent/providers.py` + dynamic preset UI in `SettingsDialog.tsx`; added `/grafana` subpath proxy in `gateway/gateway.py`; created `config/observability/` (Prometheus `:9091` + Jaeger OTLP `:4318/:16686` + provisioned Grafana `:3001`); updated `ROADMAP.md` and resolved `TASK-QUEUE.md` open questions | `docker compose config -q`, `pytest -q`, `compileall`, `tsc --noEmit`, `next build` |
| 2026-12-15 | **SpaceWeb tunnels & `O-3` `litellm` digest pin:** cleared stale reverse-tunnel `sshd` listeners on SpaceWeb (`18465/18475/18866`) so all 4 reverse tunnels (`hardpro-mobile-webui`, `hardpro-ai-control-link`, `hardpro-stage-link`, `hardpro-onec-link`) restored to `active`; pinned `ghcr.io/berriai/litellm` in `config/librechat/docker-compose.yml` to `sha256:929120feb76d45552a9514f1b22a30a18d1ba1fbd0518a70dae63be5dc956759` (`O-3` closed) | `systemctl is-active`, `pytest -q`, `compileall` |
| 2026-12-15 | **Live rig verification, `O-1`/`O-2` hardening & `T-1.2` physical reboot (`33e8301` + host ops):** skipped `<32`-token micro-probes in `_compute_regression`, set `MIYORI_TURN_LOG` (`0600`), `MIYORI_BASELINE_DECODE_TPS=440`, and `review_model=qwen4-35b-a3b`; verified live OTLP `/v1/traces` collector, live `ask_model("review")`, live `GPU 2` `flux2-klein` `variants=2` (`2.28 s`) + `member` `minimax-h3` `gen_video` (`12.57 s`), live LAN `bin/miyori-device.py` (`Windows <-> rig` `read_file`/`write_file`), `O-1` (`gpustack` rotation `401 -> 200` + SSH pubkey-only), `O-2` (`ufw` `8003/8013/8095` -> `192.168.88.206` + WG), and post-reboot auto-recovery (`2026-12-15 11:00:49`, `GPU 1` untouched at `4 MiB`, `5/5` MCP `probe_ok=True`) | `tests/test_observability_t41.py`, live rig checks (`:8775`, `:8003`, `:8180`, `:18935`, `nvidia-smi`, `ufw`) |
| 2026-12-15 | **Slice 5 (`Phase 7` citations & memory categories + `Phase 10` multi-variant media):** added sibling table `ctx_chunk_meta` (`line_start`, `line_end`, `page`, `<label>:L...-L...` citations without altering `ctx_fts`), added `memories.category` (`profile\|project\|session\|procedural\|general`) across `store.py`/`app.py`/`MemoryView.tsx`, and added `variants: 1..4` (`seed + i`) across `comfy_srv.py` (`gen_image`), `/api/media/generate`, and `CreateStudioView.tsx`; verified via Chromium QA across all 4 new/updated views | `tests/test_phase7_phase10.py`, `pytest -q`, `compileall`, `tsc --noEmit`, `next build`, Chromium QA (`0` errors) |
| 2026-12-15 | **Slice 4 (`T-5.1` Outbound HTTP Long-Poll Device Agent):** added `agent/devices.py` and `bin/miyori-device.py` over existing `httpx` (no `websockets` dependency) with single-use pairing codes, SHA-256 per-device Bearer tokens, owner isolation, capability manifest, symlink/traversal sandbox, `device_exec` tool with risk gating, and `/api/devices*` routes | `tests/test_devices_t51.py`, `pytest -q`, `compileall` |
| 2026-12-15 | **Slice 3 (`T-4.1` W3C `traceparent`, OTLP/JSONL Spans, `>3%` Regression Alert & Grafana):** added `agent/observability.py`, W3C `traceparent` propagation (`web/` -> `proxy.ts` -> `app.py` -> `core.py` -> `seppia`/MCP), `turns` columns (`trace_id`, `ttft_ms`, `decode_tok_s`, `wall_ms`), secret-redacted `MIYORI_TURN_LOG` + async `MIYORI_OTLP_ENDPOINT`, `miyori_direct_decode_regression_pct` / `miyori_direct_regression_alert` (>3%) in `telemetry.py` + `TelemetryView.tsx`, and `config/grafana/miyori-observability.json` | `tests/test_observability_t41.py`, `pytest -q`, `compileall`, `tsc --noEmit` |
| 2026-12-15 | **Slice 2 (`T-3.6` Review Lane & `#4` `/v1/chat/completions` `include_usage`):** routed `ask_model` (`agent/tools.py`) through `agent/providers.py` (`api:` OpenAI & native Anthropic `/v1/messages`, plus configured `review_model` with explicit unconfigured error), added `assert_fits` 524K check on local profiles, added admin `POST /api/providers/review` + Settings review selector, and added non-stream `usage` + streaming `stream_options.include_usage` final SSE chunk | `tests/test_review_lane_and_v1_usage.py`, `pytest -q`, `compileall`, `tsc --noEmit` |
| 2026-12-15 | **Slice 1 (`O-3` Obscura digest pin + Live UI Smoke):** pinned `mcp-browser` (`h4ckf0r0day/obscura`) to verified rig digest `sha256:75d13c945fd13596575cc26ac256944650834d7dea343a1a0b4f94d2098afe0d` in `config/mcp/docker-compose.yml` + unit assertion; verified live `hardpro-llm` MCP probe (`5/5` sidecars `closed`, `6.96–9.92 ms`), `:8180` Media Router (`200`), and Playwright Chromium click-through on `Settings -> Инструменты, MCP и Навыки` (`Проверить MCP` `200`, `Журнал MCP`) + `Медиа-студия` (`0` console errors) | `docker compose config -q`, `pytest -q`, Chromium QA + rig `ssh` smoke |
| 2026-12-14 | **Full-Stack Security/RBAC Hardening, `T-3.2` MCP UI, Accessibility/Unslop & `DESIGN.md`:** Hardened MCP sidecars (`shell=False`, traversal/OData/HTML guards, `MCP_HOST` binding); added `AuthRateLimiter` + gateway `X-Forwarded-For` & non-hanging HTTP drain; closed member RBAC & media/project isolation gaps across `agent/app.py`, `agent/mcp.py`, `comfy_srv.py`, and frontend UI; added `PRAGMA user_version` + test-runner fixes in `hub/`, strict `404`/`502` in `traceproxy/`, launch cleanup in `registry.py`; wired `T-3.2` MCP Health UI (`Probe`, admin `Reset` + `Call log`), fixed infinite Settings `/api/providers` loop, added `Escape`/focus/motion-reduce + `DESIGN.md`, ran `Adversarial Review` + `Critic`, and updated SVGs + GitHub SEO | `tests/test_mcp_sidecars_security.py`, `tests/test_platform_services_audit.py`, `tests/test_agent_hardening_and_rbacs.py`; Win `204 passed, 4 skipped`, `compileall` exit 0, `tsc --noEmit` exit 0, `detect.js` `0` noticeable findings |
| 2026-12-13 | **`T-4.2` Benchmark CLI & `CreateStudioView` GPU 2 Media Router Upgrade:** Added `bin/miyori-bench.py` (`--mode raw|agent|mcp|all`, median/p95 JSON+MD, `--fail-regression-pct` exit code `2`) and updated `CreateStudioView.tsx` + `api_media_generate` for `GPU 2 · Media Router :8180` (`image`/`video`/`upscale`, `ROUTER_MODELS` presets, `frames`, `2x`/`4x`, path normalization) | `tests/test_bench_cli.py`, `tests/test_projects_memory_media.py`, `182 passed, 4 skipped` Win, `tsc --noEmit` exit `0` |
| 2026-12-13 | **`T-3.2` MCP Health Probes, Circuit Breaker & Redacted Call Log (`0aba1a9`):** Added per-`rid` stdio demux, transport-only circuit breaker + epoch guard, `health_probe()`, 200-entry redacted ring log, `/api/mcp/{status,logs,reset}`, `mcp_health` in `/api/tools` | `tests/test_mcp_registry_health.py`, Linux `182 passed, 2 skipped`, live `:9444/api/mcp/status?probe=1` (`5/5` closed & `probe_ok=True`) |
| 2026-12-13 | **`T-3.1` Interactive Per-Tool Approval Flow (`e14ee6a`):** Added `permission_mode="ask"`, `classify_tool_risk`, secret-redacted `args_preview`, `/api/approvals*`, `ApprovalDialog.tsx`, and `"ask"` UI cards | `tests/test_tool_approvals.py`, Linux `177 passed, 2 skipped`, live `GET /api/approvals` `200`, `next build` ok |
| 2026-12-13 | **`T-2.1` & `T-2.2` Durable Turn State & Cancellation (`328f211`):** Added SQLite `turns` table, lifespan `interrupted` recovery + `cancel_all_active_turns()`, `anyio.CancelScope(shield=True)` ASGI disconnect handling, synthetic tool replies, and frontend cancel propagation | `tests/test_turns_durable_cancel.py`, Linux `171 passed, 2 skipped`, live `GET /api/turns` `200`, `next build` ok |
| 2026-12-13 | **`T-1.11` Done — `GPU 2` `media_router` (`:8180`) Integration & Live Comparative Evals (`f59008d`, `6ad03b6`):** Wired `comfy_srv.py` & `/api/media/generate` to unified `:8180` router, aligned container UID/GID (`1000:1000` + `HOME=/tmp`), added opt-in `qwen4-35b-a3b-sc117` profile, and ran live GPU 2 media + GPU 0 Stock vs `SC117` comparative evals | `benchmarks/0.2/t111-comparative-eval.md`; `flux2-klein` `2.95 s`, `pulse2x` `0.39 s`, `minimax-h3` `22.08 s`, `z-image-turbo` `7.77 s` warm, `wan2.2-a14b` `47.19 s`; `Stock` (`628.6 tok/s`, `5/5`) vs `SC117` (`647.0 tok/s`, `5/5`); `pytest` Win + Linux |
| 2026-12-13 | **`mcp-comfy` & `mcp-media` Host-Loopback Fix (`dcb07a9`):** Switched `mcp-comfy :9102` and `mcp-media :9104` to `network_mode: host` + `MCP_HOST=127.0.0.1`, mounted `config/mcp/workflows:/app/workflows:ro`, pinned container `COMFY_OUTPUT_DIR=/out`, and added `tests/test_mcp_sidecars_config.py` | All `9100..9105` on `127.0.0.1`, `media_probe` HTTP 200, live `analyze_image` `'Red'` (`633.1 ms`), `comfy_workflows` ok, `comfy_status` `:8188` loopback ok, `pytest` Win + Linux |
| 2026-12-13 | **`T-1.2` Cutover, `T-1.3` 1M Parity & `3dc5c6e` Mermaid QA:** Cut over `:9444/:9443/:8080/:8775` on `hardpro-llm` to `miyori-{agent,hub,web,gateway}.service` (`ExecStartPre=miyori-model.py check`, `Linger=yes`) preserving protected CPU/tunnel services; closed `T-1.3` (`512K` `:9444` refusal + live `:8003`/`512K` & `:8013`/`1M` parity); verified `3dc5c6e` `MermaidBlock` SVG preservation in live browser | Linux `pytest` (`157 passed, 2 skipped`), `systemctl --user`, `/healthz`, `/api/telemetry`, `/prometheus`, live `:8013` `1M`, Browser QA PASS |
| 2026-12-13 | **Local-URL HTTP Proxy Bypass (`agent/providers.py`, `agent/core.py`):** Bypassed `trust_env` system HTTP proxy for local/LAN provider & model URLs (`trust_env=not _is_local_url(...)`), plus regression test in `tests/test_providers_projects_effort.py` | Windows `pytest -q` without `NO_PROXY` (`155 passed, 4 skipped`), `compileall` exit 0 |
| 2026-12-13 | **ADR-0010 & Source-of-Truth Reconciliation (`T-1.10`):** Unified `PROJECT-MAP.md` (cross-repo matrix, continuous Nov–Dec 13 history, full tree, live rig cutover status), added `ADR-0010` + `examples/systemd/miyori-web.service`, and resolved drift across `DECISIONS.md`, `CURRENT-STATE.md`, `ARCHITECTURE.md`, `TASK-QUEUE.md`, `ROADMAP.md`, `HANDOFF.md`, `README*`, `DEVELOPMENT.md`, `SECURITY.md`, and `docs/00..08` | Read-only SSH snapshot + Linux `pytest` (`156 passed, 2 skipped` at `3dc5c6e`), Windows `pytest` (`154 passed, 4 skipped`), `compileall` exit 0 |
| 2026-12-12 | **T-6.3 Settings Center, Presets, Recharts/Mermaid, Telemetry HUD & Mobile UI:** `agent/telemetry.py`, permission modes, `/api/skills` CRUD, account export, `ChartBlock` + `MermaidBlock`, `TelemetryHud` + `/?view=telemetry`, 6 presets, `375px` mobile composer | `pytest`, `npm run build` exit 0, Desktop/Mobile QA PASS |
| 2026-12-12 | **T-6.2 RU Localization, Rudex Studio, Multi-User Auth Isolation, FTS5 Vault & Multi-API Orchestrator:** `agent/providers.py`, `agent/ctx_index.py`, PBKDF2 + `HttpOnly` cookie isolation, `/build` preview & ZIP | `pytest`, `next build`, Browser QA |
| 2026-12-12 | **T-6.1 Miyori Studio PWA (`web/`) & Two-Tier Non-Silent Auto-Compression:** Next.js 15 + `@assistant-ui/react`, `0.85` compaction + `compaction_snapshots` + `memories` | `pytest`, `npm run build`, Browser QA |
| 2026-12-12 | **T-1.9 & Hardpro-llm Live MCP Fleet:** `ADR-0009`, `seppia` speed & `mmproj-BF16.gguf` on `GPU 0`, `GPU 1` exclusion, 6 `miyori-mcp-*` containers up, post-`T-1.9` `T-1.5` (`−81.3%` tokens, `653.8 tok/s`) | `docker ps`, `benchmarks/0.2/t19-after-ab.md`, `pytest` Win + Linux |
| 2026-12-11 | **Security Remediation (`D16`) & `T-1.8` / `T-1.1` / `T-3.3`:** CSRF/SSRF/PID-identity hardening, `seppia` backend in `models/registry.py`, lazy `models/__init__.py` | `pytest`, `compileall`, live E2E |
| 2026-12-10 | **`T-1.4` / `T-1.5` A+B / `T-1.6` / `T-1.7`:** Linux process-group/zombie fixes, initial A+B & MCP transport benchmarks, Docker readiness analysis | `pytest`, runtime checks, `benchmarks/0.2/` |
