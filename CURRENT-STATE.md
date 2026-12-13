# CURRENT-STATE.md

**Version 0.1.0.** Single live status of `sayomiyori/Miyori` and `hardpro-llm`, not a marketing page.

Last verified:
- **Windows (`D:\Programming\Miyori`, Python 3.14.0, 2026-12-13):** `157 passed, 4 skipped` (21 test files, 161 tests total; passes without `NO_PROXY` even with Windows system HTTP proxy active), `compileall` exit 0.
- **Linux (`hardpro-llm`, Python 3.12.3, `~/miyori-repo/.venv`, 2026-12-13):** `159 passed, 2 skipped`, `compileall` exit 0, `web/.next` built and running behind `:8775`.
- **Live rig snapshot (`hardpro-llm`, verified 2026-12-13):** `miyori-{agent,hub,web,gateway}.service` all `enabled` + `active` (`Linger=yes`, `ExecStartPre=miyori-model.py check`); `seppia v0.6.4` live on `GPU 0 :8003` with Vision (`116 ms`, `+0 MiB`) & `512K`/`1M` parity (`T-1.3` done); `3dc5c6e` Mermaid browser QA PASS; all 6 `miyori-mcp-*` containers up on `127.0.0.1:9100..9105` with `mcp-media :9104 -> :8003` & `mcp-comfy :9102 -> :8188` host-loopback connectivity verified (`dcb07a9`).

**Repository state:** Active `main` branch tracking `https://github.com/sayomiyori/Miyori`. `.gitignore` excludes local secrets (`*.env`, `agent/mcp.json`, `auth.json`), model weights, SQLite files, `.venv/`, `web/.next/`, and `.serena/`.

---

## 1. What works

| Area | State | Evidence |
|---|---|---|
| Agent loop with tool calls | works | FastAPI loop (`agent/core.py`, `agent/app.py`), streaming SSE + OpenAI-compatible endpoint, step budget, and external API orchestrator (`agent/providers.py`) |
| Tool belt (15 built-in tools) | works | `shell`, file tools, `grep`, `http_fetch` (SSRF pinned), `web_search`, `model_list`, `gpu_status`, `skill_list`, `skill_read`, `ctx_search`, `ctx_index`, `ctx_stats`, plus `delegate_to_local_agent` / `ask_model` |
| MCP `stdio` + `Streamable-HTTP` | works | JSON-RPC `2025-06-18`; persistent `Streamable-HTTP` (`TCP_NODELAY=1`, `Mcp-Session-Id`, `${ENV_VAR}` expansion, SSE + JSON parsing); `type: "image"` saved to `workspace/media/` |
| Skills index & CRUD | works | `SKILL.md` front matter parsed, compact prompt block (`MIYORI_SKILL_PROMPT_LIMIT=30`, `MIYORI_SKILL_DESC_MAX=100`), `/api/skills` CRUD (`T-6.3`) |
| Session store & multi-user auth | works | SQLite WAL (`agent/store.py`), per-user PBKDF2 + `HttpOnly` cookie ownership isolation, `ephemeral` mode, account export, `X-Miyori-Session-Id` reuse |
| Model switchboard | works | `models/registry.py`: `seppia` (`MODEL`, `--vision`, `--quant kv=...,vision=...`, `--model-id`), `vllm`, `llama.cpp`, `external` (`health_path`); strict `GPU 0` + `GPU 2` (`GPU 1` untouched, `ADR-0009`) |
| Process liveness and stop | works | POSIX `/proc` zombie-safe (`_alive_posix` + `_reap`) and Windows `FILETIME` + `taskkill` (`_alive_windows`), tested on both platforms |
| Context policy (`512K`) + FTS5 Vault | works | `assert_fits` 524,288 ceiling + opt-outable two-tier non-silent compaction (`0.85` threshold) + clean-room SQLite FTS5 BM25 Context Vault (`agent/ctx_index.py`, auto-externalizing `>16KB` tool payloads) |
| Miyori Studio PWA (`web/`) | works | Next.js 15 + `@assistant-ui/react@0.15.40` (`web/`): RU/EN UI, 10-section Settings Center & Rudex Studio (+6 presets), Recharts + Mermaid blocks, Telemetry HUD + `/?view=telemetry`, Projects preview/ZIP, mobile `375px` composer; `agent/ui.html` kept as zero-build fallback |
| Live Telemetry & Prometheus | works | `agent/telemetry.py`: `seppia /v1/stats` + `nvidia-smi` + `/proc/stat` + `/agent/api/telemetry/prometheus` |
| Test suite & compile check | **161 tests** (`157 passed, 4 skipped` Win; `159 passed, 2 skipped` Linux) | `python -m pytest -q` (local URLs bypass system proxy via `trust_env=not _is_local_url(...)`) + `python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp` |
| 0.2 Benchmarks (`T-1.5`, `T-1.6`) | measured | In-repo harness `experiments/02-three-way/`; reports in `benchmarks/0.2/ab-three-way.md`, `mcp-transport.md`, `t19-after-ab.md` (LibreChat Scenario C closed by `ADR-0010`) |
| License | Apache-2.0 | `LICENSE`, `NOTICE`, `pyproject.toml` |

---

## 2. Live `hardpro-llm` Snapshot (verified 2026-12-13)

- **Host:** `hardpro-llm` (`Ubuntu 24.04.5 LTS`, kernel `6.8.0-151-generic`, EPYC 7543, bare-metal BAR1 P2P `OK` 6/6 GPU pairs).
- **GPU 0 (`20,337 / 24,576 MiB`):** `/srv/models/seppia134/bin/seppia` (`seppia v0.6.4`) via `hardpro-seppia-brain.service`, serving `qwen4-35b-a3b` (`UD-IQ4_XS` + `dflash2`, `kv=seal2`, `--embed-host`, `--ctx 524288`, `0.0.0.0:8003`). `seppia --vision` defaults to `auto`, auto-discovering `mmproj-BF16.gguf` (`861 MiB`): live `POST /v1/chat/completions` with a 16×16 red PNG returned `'red'` (`HTTP 200`, `116.0 ms`) and `GPU 0` VRAM stayed at `20,337 MiB` (`+0 MiB`, `T-3.5` done). `/v1/models` reports `max_model_len: 524288`, `input_modalities: ["text", "image"]`.
- **GPU 1 (`4 / 24,576 MiB`):** Idle; excluded/untouched by Miyori (`ADR-0009`).
- **GPU 2 (`21,668 / 24,576 MiB` used):** `Strata` (`unbound-512.json`, `:8095`, orphan `PPID=1`, `21,668 MiB`). `hardpro-comfyui.service` (`:8188`) and `hardpro-media-comfyui.service` (`:8199`) are user systemd units on demand; heavy `GPU 2` generation requires freeing `Strata` first.
- **Docker:** All 6 `miyori-mcp-*` containers bind strictly to `127.0.0.1:9100..9105` (`config/mcp/docker-compose.yml`); `hardpro-gpustack-pilot` (`v2.3.1`) up on `127.0.0.1:18935`. `mcp-comfy :9102` and `mcp-media :9104` use `network_mode: host` with `MCP_HOST=127.0.0.1` so they reach host loopback services past UFW without exposing `:9102`/`:9104` to the LAN: `media_probe` reaches `127.0.0.1:8003` (`HTTP 200`), `analyze_image` returns `'Red'` (`633.1 ms`), `comfy_workflows` reads `/app/workflows:ro`, `COMFY_OUTPUT_DIR=/out` is pinned, and `comfy_status` reaches `127.0.0.1:8188` (`ConnectError` in `26.6 ms` when stopped; `ok: true` against a loopback `:8188` probe).
- **Systemd cutover (`T-1.2` done 2026-12-13):** `miyori-agent.service` (`:9444`, with `ExecStartPre=miyori-model.py check`), `miyori-hub.service` (`:9443`), `miyori-web.service` (`:8080`), and `miyori-gateway.service` (`LAN :8775`) are all `enabled` and `active` (`Linger=yes`), serving out of `~/miyori-repo` with `config/miyori/miyori.env` (`chmod 600`) and `agent/mcp.json`. Protected legacy units (`hardpro-openwebui :8765` for `hardpro-mobile-webui`, `hardpro-catalog :8767`, `hardpro-widget :8766`, `hardpro-seppia-brain :8003`, `hardpro-3d-factory :8188`, `hardpro-trace :9090`, reverse SSH tunnels) remain active and untouched.

---

## 3. Genuine Open Gaps (not yet implemented or deployed)

| Gap | Status / Why it matters |
|---|---|
| Full host reboot test (`T-1.2` tail) | User systemd cutover (`Linger=yes`, all 4 `miyori-*` units `enabled` + `active`, restart verified) is live; physical box reboot deferred to maintenance window |
| `GPU 2` `ComfyUI` live generation (`T-1.11` tail) | `mcp-comfy :9102` loopback `:8188` reachability, `/app/workflows:ro` mount, and `COMFY_OUTPUT_DIR=/out` are fixed & verified; real `GPU 2` generation awaits freeing `Strata :8095` (`21.7 GiB`), starting `hardpro-media-comfyui.service` (`:8199`) / `hardpro-comfyui.service` (`:8188`), and exporting real workflow JSONs into `config/mcp/workflows/` |
| Durable task turns & cancellation (`T-2.1`, `T-2.2`) | In-flight turn lives in one HTTP request; process restart leaves turn incomplete (Temporal planned in Phase 2) |
| Interactive per-tool approval dialog (`T-3.1`) | Backend supports `permission_mode` (`auto`/`no_shell`/`safe_read`) + `disabled_tools`, but interactive per-call approval prompt + MCP health registry (`T-3.2`) are open |
| Per-device tokens & full audit trail | Multi-user PBKDF2 + `HttpOnly` cookie isolation works (`T-6.2`), while per-device pairing/tokens and immutable audit logging wait for Phase 5 / Phase 10 |
| Windows `shell` tool | `shell` uses `bash`; absent on Windows by design |
| `workspace/` content | Private user projects/skills stay outside git; created on first run |

---

## 4. Verified Evidence Log

**Windows (`D:\Programming\Miyori`, Python 3.14.0, 2026-12-13):**

```
python -m pytest -q                                                    -> 157 passed, 4 skipped in 27.05s
python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp -> exit 0
```

**Windows `web/` & compose (2026-12-12, `3dc5c6e`):**

```
docker compose -f config/mcp/docker-compose.yml config -q              -> exit 0
cd web && npm run build                                                -> exit 0
Desktop (1366x860) & Mobile (375x812) Browser QA                       -> PASS (0 console errors)
```

**Linux (`hardpro-llm`, Python 3.12.3, `~/miyori-repo/.venv`, 2026-12-13):**

```
python -m pytest -q                                                    -> 159 passed, 2 skipped
python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp -> exit 0
docker compose -f config/mcp/docker-compose.yml config -q              -> exit 0
MIYORI_MODELS_FILE=config/miyori/profiles.json bin/miyori-model.py check -> ok: true, problems: []
T-1.2 cutover (miyori-{agent,hub,web,gateway}.service)                 -> all 4 enabled + active; /healthz, :8080, :8775, /api/telemetry, /prometheus 200 OK; restart OK
POST :8003/v1/chat/completions (16x16 red PNG, enable_thinking=false)  -> HTTP 200 in 116.0ms, 'red', GPU 0 VRAM 20225–20337 MiB (+0 MiB)
T-1.3 (512K live :9444 refusal + live :8003 512K & :8013 1M parity)    -> context_exceeds_model_limit raised; 524288 == 524288 & 1048576 == 1048576 (MATCH=True)
3dc5c6e MermaidBlock browser QA (light -> Hardcore Dev -> Чистый фокус) -> PASS (SVG preserved, 0 console/post-login HTTP errors)
mcp-comfy :9102 & mcp-media :9104 (host-loopback fix, dcb07a9)         -> 9100..9105 127.0.0.1-only; media_probe HTTP 200; analyze_image 'Red' (633.1ms); comfy_workflows ok; comfy_status :8188 ok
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
- **Physical server reboot (`T-1.2` tail):** `Linger=yes`, `enable --now`, and `systemctl --user restart` passed for all 4 `miyori-*` units; full host power-cycle awaits a maintenance window.
- **`GPU 2` `ComfyUI` live generation & `seppia` eval (`T-1.11` tail):** `mcp-comfy :9102` loopback connectivity, `/app/workflows:ro`, and `mcp-media :9104` -> `seppia :8003` are verified; real `GPU 2` `ComfyUI` image/video run awaits freeing `Strata :8095` (`21.7 GiB`) and placing real exported workflow JSONs in `config/mcp/workflows/`.
- **Container image digests & host ops:** `litellm:main-stable` and `h4ckf0r0day/obscura` remain tag-pinned rather than digest-pinned; legacy host credential rotation (external SSH-MCP & `gpustack` bootstrap) and LAN `ufw` policy (`8003/8095/8013`) are maintainer-owned host checks.

### Known rough edges
1. `agent/core.py` estimates prompt tokens by characters (`MIYORI_CHARS_PER_TOKEN`); a tool-heavy turn can still hit engine capacity before the heuristic does.
2. `hub/app.py` stores benchmark history in SQLite without a schema version.
3. `traceproxy` defaults to a fixed port map (`run.sh`), as an opt-in convenience.
4. The OpenAI-compatible agent endpoint (`/v1/chat/completions`) uses its own tool belt rather than caller-supplied `tools`, and does not echo raw token counts in SSE chunks.
5. No rate limiting on endpoints.
6. `_alive_windows` treats `ERROR_ACCESS_DENIED` as "alive" (deliberate).

---

## 6. Recent changes

| Date | Change | Evidence |
|---|---|---|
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
