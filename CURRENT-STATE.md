# CURRENT-STATE.md

**Version 0.1.0.** Single live status of `sayomiyori/Miyori` and `hardpro-llm`, not a marketing page.

Last verified:
- **Windows (`E:\Work\Miyori`, Python 3.14.8, 2026-12-16):** `274 passed, 4 skipped` (includes `U-1` Temporal + systemd worker unit, `U-2` gVisor `runsc`/`runsc-host` + ToolHive `thv run` MCP sandbox + stdio secret scrubbing, `U-3` Qdrant + local retrieval, `U-4` Langfuse, `U-5` vLLM multi-stream, `T-3.8` live 1C:Retail mTLS reader MCP + loopback OData HTTP test, `T-6.6` account/per-model prompts & library import, Phase 8/9), `compileall` exit 0, `cd web && npx tsc --noEmit --incremental false && npm run build` exit 0 (`Route /`: `464 kB`).
- **Linux (`hardpro-llm`, Python 3.12.3, `~/miyori-repo/.venv`, checked 2026-12-16):** `~/miyori-repo` synced; **`276 passed, 2 skipped`**, `compileall` exit 0, `web/` `tsc` + `next build` exit 0, `miyori-model.py check` `ok: true`; all 6 `miyori-*` user units (`agent`, `hub`, `web`, `gateway`, `temporal-worker`, `spaceweb-link`) + `hardpro-onec-link` + `hardpro-catalog` `active running`; **6/6** `miyori-mcp-*` containers running `ro=true` under gVisor (`runsc` / `runsc-host`) with `probe_ok=True` (`onec` exposing 10 tools including live read-only `reader://odata` over mTLS `:18771`, `22,588` 1C:Розница variants, live `onec_order` verified on `0000-000550`); external `https://studio.hard-pro.ru/` verified end-to-end (authenticated + unauthenticated Browser QA: inline image `1240x1754` rendered, Settings verified, `0` console/5xx errors + `onec_report` SSE chat); `/srv/models/miyori-workspaces` populated with `160` skills, `17` plugin packs, `134` `DESIGN.md` brand references, and `20` MCP catalog entries; `GPU 0` `20,413 MiB` (`seppia v0.6.4`), **`GPU 1` untouched at `4 MiB`**, `GPU 2` `18,868 MiB` (`media_router :8180`).

**Repository state:** Active `main` branch tracking `https://github.com/sayomiyori/Miyori`. `.gitignore` excludes local secrets (`*.env`, `agent/mcp.json`, `config/miyori/prompts.json`, `config/mcp/data/`, `auth.json`), model weights, SQLite files, `.venv/`, `web/.next/`, and `.serena/`.

---

## 1. What works

| Area | State | Evidence |
|---|---|---|
| Agent loop, workflows, orchestrator & approvals | works | FastAPI loop (`agent/core.py`, `agent/app.py`, `agent/prompts.py` `team` vs `engineering` + 11 per-model prompt adapters & `/api/prompts*`), SQLite `turns` + `workflows` (`agent/workflows.py` + `BoundedSubagentPool`), `cancel_turn` + ASGI disconnect shield (`T-2.1`/`T-2.2`), `permission_mode="ask"` (`T-3.1`), Orchestrator & Auto-Review modes, `office_preview.py`, live `reasoning_delta`, OpenAI shim + `include_usage` |
| Tool belt (19 built-in tools) | works | `shell`, file tools, `grep`, `http_fetch` (SSRF pinned), `web_search`, `model_list`, `gpu_status`, `skill_list`, `skill_read`, `ctx_search`, `ctx_index`, `ctx_stats`, `doc_ingest`, `memory_graph_add`, `memory_graph_query`, `device_exec`, `ask_model`, `delegate_to_local_agent` |
| MCP `stdio` + `Streamable-HTTP` & widgets | works | JSON-RPC `2025-06-18`; persistent `Streamable-HTTP` (`TCP_NODELAY=1`, `Mcp-Session-Id`), per-`rid` stdio demux, `health_probe()`, transport-only circuit breaker, secret-redacted 200-entry call log (`T-3.2`), hardened Docker compose (`read_only`, `cap_drop: ALL`, `no-new-privileges`, `tmpfs`), validated declarative MCP Apps widgets (`McpWidgetRenderer`) |
| Skills index, plugins, CRUD & git/subtree | works | Multiline YAML `SKILL.md` front matter + plugin packs (`agent/skills.py`, `/api/plugins*`), compact prompt block (`MIYORI_SKILL_PROMPT_LIMIT=30`), `/api/skills` CRUD, git commit history & rollback (`bin/miyori-skills.py`, `/api/skills/history`, `/api/skills/{name}/rollback`), `bin/miyori-library-import.py` (`160` skills, `17` plugins, `134` `DESIGN.md`, `20` MCP catalog connectors) |
| Session store & multi-user auth | works | SQLite WAL (`agent/store.py`), per-user PBKDF2 + `HttpOnly` cookie ownership isolation, `ephemeral` mode, account export, `X-Miyori-Session-Id` reuse |
| Model switchboard | works | `models/registry.py`: `seppia`, `vllm`, `llama.cpp`, `external` (`health_path`), `systemd_unit`; strict `GPU 0` + `GPU 2` (`GPU 1` untouched, `ADR-0009`) |
| Process liveness and stop | works | POSIX `/proc` zombie-safe (`_alive_posix` + `_reap`) and Windows `FILETIME` + `taskkill` (`_alive_windows`), tested on both platforms |
| Context policy (`512K`), Hybrid Vault & KG | works | `assert_fits` 524,288 ceiling + two-tier compaction (`0.85` threshold) + SQLite FTS5 BM25 + optional vector/reranker RRF (`ctx_chunk_vec`, `ctx_chunk_meta` line/page citations) + SQLite Temporal Knowledge Graph (`agent/memory_graph.py`) |
| Miyori Studio PWA (`web/`) | works | Next.js 15 + `@assistant-ui/react@0.15.40` (`web/`): RU/EN UI, Orchestrator/Auto-Review switch, `HoloProgressBar`, inline media + `206` video + `OfficePreview`, `McpWidgetRenderer`, `ModelPicker` subgroups, white-label `BrandProvider`, `ApprovalDialog`, GPU 2 Media Router (`variants: 1..4`), 10-section Settings + Rudex Studio, Recharts + Mermaid, Telemetry HUD |
| Live Telemetry, Observability & Bench CLI | works | `agent/telemetry.py` + `agent/observability.py` (W3C `traceparent`, redacted `MIYORI_TURN_LOG`, OTLP/HTTP, `>3%` decode alert) + `config/observability/` (Prometheus `:9091`, Jaeger `:16686`, Grafana `:3001` via `/grafana/`) + `bin/miyori-bench.py` (`T-4.2`) |
| Test suite & compile check | **278 tests** (`274 passed, 4 skipped` Win; `276 passed, 2 skipped` Linux) | `python -m pytest -q` + `python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp config/retrieval tests` + `cd web && npx tsc --noEmit --incremental false && npm run build` |
| 0.2 & T-1.11 Benchmarks | measured | `experiments/02-three-way/` + live evals in `benchmarks/0.2/ab-three-way.md`, `mcp-transport.md`, `t19-after-ab.md`, and `t111-comparative-eval.md` |
| License | Apache-2.0 | `LICENSE`, `NOTICE`, `pyproject.toml` |

---

## 2. Live `hardpro-llm` Snapshot (verified 2026-12-15)

- **Host:** `hardpro-llm` (`Ubuntu 24.04.5 LTS`, kernel `6.8.0-151-generic`, EPYC 7543, bare-metal BAR1 P2P `OK` 6/6 GPU pairs, booted `2026-12-15 11:00:49`, `up 6:19` at read-only check).
- **GPU 0 (`20,515 / 24,576 MiB`):** `/srv/models/seppia134/bin/seppia` (`seppia v0.6.4`, CUDA toolkit `13.5`) via `hardpro-seppia-brain.service`, serving Stock `qwen4-35b-a3b` (`UD-IQ4_XS` + `dflash2`, `kv=seal2`, `--embed-host`, `--ctx 524288`, `0.0.0.0:8003`, `input_modalities: ["text","image"]`; opt-in `qwen4-35b-a3b-sc117` in `profiles.json`). Live `T-1.11` comparative eval (`2026-12-13`): `Stock` (`628.6 tok/s`, **`5/5`**) vs `SC117` (`647.0 tok/s`, **`5/5`**); `sayomiyori/qwen4-35b-a3b-lab` 31-stage peak on `seppia main cu135`: `691.2` (`int8` 262K), `680.0` (`seal2` 512K), `807.2` (`hybrid` edit).
- **GPU 1 (`4 / 24,576 MiB`):** Idle; excluded/untouched by Miyori (`ADR-0009`).
- **GPU 2 (`18,744 / 24,576 MiB`):** Unified `media_router` (`hardpro-media-router.service` on `127.0.0.1:8180`, `always_on_healthy: true`, `total_served: 16`) orchestrating `hardpro-media-tela :8181`, `hardpro-media-edserver :8182`, `hardpro-media-upscaler :8183`, and on-demand `hardpro-media-comfyui :8199`. Declared as `comfyui` external (`:8180 /health`) in `config/miyori/profiles.json`.
- **Docker (10 containers `Up`):** All 6 `miyori-mcp-*` containers (`127.0.0.1:9100..9105`), 3 observability containers (`miyori-prometheus :9091`, `miyori-grafana :3001`, `miyori-jaeger :4318/:16686`), and `hardpro-gpustack-pilot :18935` (`v2.3.1`).
- **Systemd & Checkout:** `miyori-{agent,hub,web,gateway}.service` + `miyori-spaceweb-link` + protected `hardpro-*` units all `active running`. `~/miyori-repo` sits at `7f5849b` with 8 uncommitted operator edits in `agent/` & `web/` (`_attachment_disposition` UTF-8 download filenames, admin workspace role fix, chat `CreatedFileCard` opening in `ArtifactDrawer`, and `aria-label` polish) + untracked `config/mcp/data/`.

---

## 3. Genuine Open Gaps (not yet implemented or deployed)

| Gap | Status / Why it matters |
|---|---|
| Phase 8 — Documents (`MinerU` / `PaddleOCR` / `Docling`) | `agent/office_preview.py` handles UI preview of `.pptx`/`.docx`/`.xlsx`/`.csv`/`.zip`, while `docs_srv.py` uses `MarkItDown`; full 300-page scanned PDF OCR/layout ingestion remains open |
| Phase 9 — Voice (`Pipecat` + `Qwen3-ASR/TTS`) | Realtime `<2s` voice pipeline with barge-in and on-demand ASR/TTS catalog profiles remains open |
| Live `seppia` binary & external embedding endpoint | `hardpro-llm` `GPU 0` runs `seppia v0.6.4` (`644.6 tok/s` baseline) rather than `seppia main cu135` (`680.0–691.2 tok/s` in `qwen4-35b-a3b-lab`), and `MIYORI_EMBED_BASE` / `MIYORI_RERANK_BASE` are ready in `ctx_index.py` but unset on the host until an embedding server is started |
| Rig sync & Linux verification after `7f5849b` | `hardpro-llm` holds 8 uncommitted local edits at `7f5849b`; reconciling those edits and re-running Linux `pytest` + `docker compose up -d` for hardened MCP & `ADR-0011` code awaits rig deployment |
| Windows `shell` tool | `shell` uses `bash`; absent on Windows by design |
| `workspace/` content | Private user projects/skills stay outside git; created on first run |

---

## 4. Verified Evidence Log

**Windows (`D:\Programming\Miyori`, Python 3.14.0, 2026-12-15):**

```
.\.venv\Scripts\python.exe -m pytest -q                                            -> 240 passed, 4 skipped
.\.venv\Scripts\python.exe -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp -> exit 0
cd web && npx tsc --noEmit --incremental false && npm run build                    -> exit 0
```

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
| 2026-12-16 | **`U-5` Multi-stream `vLLM` on `GPU 0`, `gVisor runsc-host` (`6/6` MCP) & Live `ToolHive` (`thv run`):** hardened `models/registry.py` (`vllm` `bin`/`chat_template`/`max_num_seqs`, `XDG_RUNTIME_DIR` for `systemd_unit`, post-eviction VRAM drain polling, profile `env`), added opt-in `qwen3.5-9b-vllm` (`:8043`, 262K, `@16`) + `systemd_unit` on `qwen4-35b-a3b`, benchmarked live `seppia` vs `vLLM` on `GPU 0` (`649.7 tok/s` `@8`, `0` errors vs `seppia` `3/8` `503`), added `runsc-host` (`--network=host`) so `mcp-comfy`/`mcp-media` run under gVisor `4.19.0-gvisor` (`6/6` `probe_ok=True`), and fixed `McpServer` `sandbox="toolhive"` (`thv run` Streamable-HTTP proxy + `thv rm`, verified live with `python:3.12-slim`) | `benchmarks/0.2/u5-vllm-multistream.md`, `tests/test_u5_vllm_multistream.py`, `tests/test_u2_mcp_sandbox_and_worker_unit.py`, Win `269 passed, 4 skipped`, Linux `271 passed, 2 skipped`, `miyori-model.py check` ok |
| 2026-12-16 | **`U-2` gVisor (`runsc`) / ToolHive MCP Isolation & `miyori-temporal-worker.service`:** added `runtime: ${MCP_SANDBOX_RUNTIME:-runc}` to bridge MCP sidecars + `bin/miyori-gvisor-setup.sh`; added `sandbox="gvisor"\|"docker"\|"toolhive"` launcher & `_safe_stdio_environ` secret scrubbing in `agent/mcp.py` + `GET /api/mcp/sandbox`; added `examples/systemd/miyori-temporal-worker.service` | `tests/test_u2_mcp_sandbox_and_worker_unit.py`, Win `265 passed, 4 skipped`, `compileall` exit 0 |
| 2026-12-16 | **`U-1` Temporal Server & Worker (`agent/temporal_bridge.py`):** added optional Temporal bridge (`MiyoriWorkflow`, `run_miyori_step`, lazy `temporalio`), `bin/miyori-temporal-worker.py`, `/api/workflows/temporal/status` & `/api/workflows/{wf_id}/temporal/{start,status,cancel}`, and `config/temporal/docker-compose.yml` (`127.0.0.1:7233/:8233`, `/data/temporal.db`) | `tests/test_u1_temporal.py`, Win `261 passed, 4 skipped`, `compileall` exit 0 |
| 2026-12-16 | **`U-4` Langfuse Prompt & Eval Stack + `U-3` Qdrant Backfill (`bin/miyori-reindex.py`):** added secret-redacted Langfuse `/api/public/ingestion`, `/api/public/scores`, and `/api/public/v2/prompts` client + `/api/observability/langfuse*` routes; created `config/langfuse/` (`langfuse:2.95.11` + `postgres:16-alpine` on `127.0.0.1:3002`, `TELEMETRY_ENABLED=false`); added `ctx_index.backfill_qdrant()` + `bin/miyori-reindex.py` | `tests/test_u4_langfuse_and_reindex.py`, Win `259 passed, 4 skipped`, `compileall` exit 0 |
| 2026-12-16 | **`U-3` Qdrant + Local CPU Embed/Rerank Stack (`config/retrieval/`):** added Qdrant REST backend (`MIYORI_QDRANT_URL`/`MIYORI_QDRANT_COLLECTION`, owner-isolated filters, RRF + `ctx_chunk_meta` citations, purge, SQLite fallback) to `agent/ctx_index.py`; created `config/retrieval/` (`qdrant/qdrant:v1.13.4` `:6333` + CPU-only FastEmbed/CrossEncoder `:9110`, `127.0.0.1` loopback-only) | `tests/test_u3_qdrant_retrieval.py`, Win `256 passed, 4 skipped`, `compileall` exit 0 |
| 2026-12-16 | **Phase 9 (`T-9.1` Voice), PDF Inline Preview & Workspace Media Fixes:** added `agent/voice.py` + `/api/voice/{status,transcribe,speak,turn}` (through `core.run_turn`) + opt-in `qwen3-asr`/`qwen3-tts` profiles + frontend `MediaRecorder`/server-TTS/barge-in/`MorphOrb` reactivity; fixed PDF `inline` preview headers (`_preview_response` + `inline=1`), workspace image/video inline rendering (`extractWorkspaceMedia` in `ChatView.tsx`), and anti-refusal / exact-path directive in `_system_prompt()` | `tests/test_voice_phase9.py`, `tests/test_media_inline_and_pdf_preview.py`, Win `254 passed, 4 skipped`, `tsc` & `next build` exit 0 |
| 2026-12-16 | **Phase 8 (`T-8.1` Document Intelligence & OCR):** added `agent/doc_ingest.py` (`--- Page N ---` PDF/DOCX/PPTX/XLSX/image ingestion, `MIYORI_DOC_PARSER_URL` MinerU/Docling adapter, `MIYORI_OCR_URL` PaddleOCR + `seppia` Vision-OCR fallback), `doc_ingest` tool + `ctx_index` rich-doc routing, `POST /api/docs/ingest`, `docs_srv.py` `doc_parse`/`doc_ocr`, and `ctx_index.chunk_text_with_meta` page-boundary flush | `tests/test_doc_ingest_phase8.py` (300-page scan citations), Win `248 passed, 4 skipped`, `compileall` exit 0 |
| 2026-12-15 | **`ADR-0011` Lean Phase Closures (Phases 2, 3, 6, 7), SVG/Doc Sync & Rig Check:** added `agent/workflows.py` (SQLite durable workflows + `BoundedSubagentPool` in `core.py`), hardened `config/mcp/docker-compose.yml` (`read_only`, `cap_drop: ALL`, `no-new-privileges`, `tmpfs`) + git/subtree skills versioning (`agent/skills.py`, `bin/miyori-skills.py`, `/api/skills/history`, `/api/skills/{name}/rollback`), declarative MCP Apps widgets (`agent/mcp.py` + `McpWidgetRenderer.tsx`), hybrid vector+BM25+reranker retrieval (`ctx_chunk_vec` in `ctx_index.py`) & SQLite Temporal Knowledge Graph (`agent/memory_graph.py`, `memory_graph_add`/`memory_graph_query`, `/api/memory/graph*`); synced SVGs/READMEs with `qwen4-35b-a3b-lab` & `rtx3090-videogen-lab`; verified `hardpro-llm` runtime via read-only SSH (`7f5849b` + 8 uncommitted edits, 10/10 HTTP `200`, 10/10 Docker `Up`, `GPU 1` `4 MiB`) | `tests/test_workflows_phase2.py`, `tests/test_phase3_sandbox_and_skills_git.py`, `tests/test_mcp_widgets_phase6.py`, `tests/test_memory_phase7.py`; Win `240 passed, 4 skipped`, `compileall` exit 0, `tsc` + `next build` exit 0 |
| 2026-12-15 | **Orchestrator/Auto-Review Tool Loop, `office_preview.py`, `HoloProgressBar` 3D Orb, `ModelPicker` Subgroups & White-Label Branding (`7f5849b`):** added `.pptx`/`.docx`/`.xlsx`/`.csv`/`.zip` preview (`agent/office_preview.py`, `OfficePreview.tsx`) & resizable `ArtifactDrawer`; embedded 3D particle orb in composer; added Normal/Orchestrator/Auto-Review modes (`_run_subagent_loop`, read-only reviewer snapshots) & `TelemetryHud` API/local switching; added `/api/brand`, `/api/manifest`, `BrandProvider.tsx`; added `ModelPicker.tsx` subgroups + `Unbound` + `systemd_unit` in `models/registry.py` | `tests/test_office_preview.py`, `tests/test_orchestrator_autoreview_telemetry.py`, `tests/test_brand_config.py`, `tests/test_model_groups_and_systemd.py`; Win `227 passed, 4 skipped`, `compileall` exit 0, `tsc` + `next build` exit 0 |
| 2026-12-15 | **Live `reasoning_delta` Streaming, Chat Media, `206` Video Streaming & Scroll Fix (`e414241`):** added batched `reasoning_delta` events without altering `_chat_stream` signature, moved step log under message + stabilized `ThreadPrimitive` scroll, added `HoloProgressBar.tsx`, inline media + PDF/audio/MD `ArtifactDrawer` preview, `Range`/`206` in `proxy.ts`, and `minimax-h3*` 32px dimension alignment | `tests/test_live_reasoning_stream.py`, `tests/test_comfy_router_unit.py`; Win `216 passed, 4 skipped`, rig `206` Range check |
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
