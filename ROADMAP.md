# ROADMAP.md

Version 0.1.0. Phases are exit-criteria driven; a phase is done when the criterion
is demonstrated, not when the code exists.

## PHASE 0 — Extraction and baseline *(done)*

- Code extracted into one clean repository with no inherited history.
- Agent, switchboard, hub, gateway, trace proxy and CLI assembled from the working
  implementation, renamed and sanitized.
- Context policy (512K default, per-profile ceiling) implemented and tested.
- Documentation set written; test suite green.

Exit criterion: `pytest` green, every documented feature traceable to a file.

## PHASE 1 — Model foundation & rig cutover *(done 2026-12-15)*

Updated 2026-12-15 (`ADR-0010`, `T-1.11`, `T-1.2`): All Phase 1 cutover, context-policy, MCP media-router, live `Stock` vs `SC117` eval, and physical server reboot (`2026-12-15 11:00:49`) exit criteria verified (`215 passed, 2 skipped` Linux, `213 passed, 4 skipped` Windows).

| # | Item | State |
|---|---|---|
| 1 | Linux verification of the platform layer (`_alive_posix`, `_terminate_posix` on real process groups) | **done 2026-12-10 (`T-1.4`)** — 56 passed + 17/17 runtime checks; full Linux suite verified (`157 passed, 2 skipped`, 2026-12-13) |
| 2 | Benchmark: raw model / Miyori agent (`T-1.5` A+B + post-`T-1.9`) | **done 2026-12-12** — `benchmarks/0.2/ab-three-way.md` & `t19-after-ab.md`; LibreChat Scenario C closed (`ADR-0010`) |
| 3 | MCP transport comparison (`stdio` vs persistent `Streamable-HTTP`) | **done 2026-12-10 (`T-1.6`)** & adopted **2026-12-12 (`ADR-0009`, `T-1.9`)** |
| 4 | End-to-end run against a real local model from this tree | **done 2026-12-11 (`T-1.1`)** + **2026-12-12 (`T-1.9`)** |
| 5 | `systemd` units (`miyori-*` + `miyori-web.service`) installed on the reference installation | **done 2026-12-15 (`T-1.2`)** — all 4 `enabled` + `active` (`Linger=yes`), restart & physical host power-cycle auto-recovery verified |
| 6 | `miyori-model check` wired as pre-flight gate in the service start path | **done 2026-12-13 (`T-1.2`)** — `ExecStartPre` in `miyori-agent.service` |
| 7 | Context policy validated end-to-end against live `seppia` (`512K` & `1M` refusal test) | **done 2026-12-13 (`T-1.3`)** — live `:9444` refusal + live `:8003` (`512K`) & `:8013` (`1M`) parity verified |

Exit criterion: after a reboot, `web/`, `agent`, `hub`, `gateway`, and `seppia` come up from `miyori-repo` without manual commands; `T-1.3` refusal check and Linux `pytest` pass.

Per `ADR-0010` (2026-12-13), **Miyori Studio (`web/`) + FastAPI `agent/`** is the settled core stack; LibreChat (`config/librechat/`) is retained only as an optional historical template.

## PHASE 2 — Durable sessions *(done 2026-12-15: `T-2.1`, `T-2.2`, `workflows.py` per `ADR-0011`)*

1. **Done (`T-2.1`, `328f211`):** Durable SQLite `turns` table, immutable terminal states, startup `"interrupted"` recovery, and graceful lifespan shutdown (`cancel_all_active_turns()`).
2. **Done (`T-2.2`, `328f211`):** Cooperative `cancel_turn` API, `anyio.CancelScope(shield=True)` ASGI disconnect handling, synthetic tool-pair replies, and frontend cancel propagation.
3. **Done (`ADR-0011`, 2026-12-15):** SQLite durable `workflows` + `workflow_steps` checkpointing (`agent/workflows.py`), startup crash recovery (`recover_interrupted_workflows()`), step-skipping `resume_workflow()`, `/api/workflows*`, and `BoundedSubagentPool` (`MIYORI_MAX_SUBAGENTS`) gating `_run_subagent_loop` instead of an external Temporal cluster.

Exit criterion: kill the agent mid-turn; on restart the session shows a terminal
state, never a hung "working". *(Verified for both `turns` and `workflows`.)*

## PHASE 3 — Tools and MCP hardening *(done 2026-12-15: `T-3.1`, `T-3.2`, hardened compose & git skills per `ADR-0011`)*

1. **Done (`T-3.1`, `e14ee6a`):** Per-tool risk classification (`read`/`write`/`dangerous`), `permission_mode="ask"`, fail-closed approval flow (`/api/approvals*`), and `ApprovalDialog.tsx` in Miyori Studio.
2. **Done (`T-3.2`, `0aba1a9`):** Non-destructive `health_probe()`, transport-only circuit breaker (`closed`/`open`/`half_open`), secret-redacted 200-entry call log, `/api/mcp/{status,logs,reset}`.
3. **Done (`ADR-0011`, 2026-12-15):** Hardened `config/mcp/docker-compose.yml` (`read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, bounded `tmpfs`, `127.0.0.1` loopback, digest-pinned `obscura`) + workspace/symlink containment; git & `git subtree` skills versioning (`agent/skills.py`, `bin/miyori-skills.py`, `/api/skills/history`, `/api/skills/{name}/rollback`) instead of an external ToolHive daemon.

Exit criterion: a malicious MCP server cannot read files outside the workspace, and
every consequential tool call is in the log. *(Verified via path/symlink containment & redacted MCP call-log tests.)*

## PHASE 4 — Observability *(done 2026-12-15: `T-4.1` + `T-4.2`)*

1. **Done (`T-6.3`, `T-4.1`):** Prometheus `/metrics`, live `seppia /v1/stats`, NVML GPU telemetry, `/proc/stat` snapshots (`agent/telemetry.py`), W3C `traceparent` (`web/` -> `proxy` -> `agent` -> `seppia`/MCP), secret-redacted `MIYORI_TURN_LOG`, OTLP/HTTP trace export (`Jaeger :4318/:16686`), `>3%` direct decode regression alert (`MIYORI_BASELINE_DECODE_TPS`), provisioned Prometheus (`:9091`) + Grafana (`:3001` via `/grafana/`), and `config/grafana/miyori-observability.json` (`Langfuse` omitted/optional per `ADR-0011`).
2. **Done (`T-4.2`):** Benchmark CLI (`bin/miyori-bench.py`) emitting dated median + p95 JSON/Markdown reports and failing (`exit 2`) on regression above threshold.

Exit criterion: a regression above 3% on the direct path is visible in a dashboard
without reading logs. *(Verified live 2026-12-15.)*

## PHASE 5 — Multi-device access *(done 2026-12-15: `T-5.1` outbound HTTP long-poll)*

1. **Done (`T-5.1`):** Outbound HTTP long-polling Device Agent (`agent/devices.py` + `bin/miyori-device.py` over `httpx`, zero inbound device ports), cryptographic pairing codes, SHA-256 per-device Bearer tokens, capability manifest, strict `--root` symlink/traversal sandbox, and `device_exec` (`list_dir`, `read_file`, `write_file`, `run_shell`).

Exit criterion: a laptop behind NAT runs a command and transfers a file through the
workspace without opening a port. *(Verified live 2026-12-15 across Windows <-> the reference installation.)*

## PHASE 6 — Frontend *(done 2026-12-15: Miyori Studio PWA + Orchestrator/Auto-Review + OfficePreview + HoloProgressBar + Declarative MCP Widgets)*

1. **Done (`T-6.1`–`T-6.3`, `T-1.2`, `3dc5c6e`, `e414241`, `7f5849b`):** `web/` deployed on the reference installation (`miyori-web.service` `:8080` behind `:8775`) with RU/EN UI, multi-user auth isolation, Orchestrator / Auto-Review mode switch, `HoloProgressBar` 3D orb, live `reasoning_delta`, inline media + `206` Range video streaming, `OfficePreview` (`.pptx`/`.docx`/`.xlsx`/`.csv`/`.zip`) + resizable `ArtifactDrawer`, `ModelPicker` subgroups, white-label `BrandProvider`, 10-section Settings Center & Rudex Studio, Recharts/Mermaid visuals, Telemetry HUD, and responsive mobile layout.
2. **Done (`ADR-0011`, 2026-12-15):** Validated declarative MCP Apps widgets (`agent/mcp.py` `validate_mcp_widget` / `extract_mcp_widgets` + `web/src/components/McpWidgetRenderer.tsx` for `metrics`, `kv`, `table`, `status`, `list`) with zero model-supplied JS/HTML.

Exit criterion: a session started on desktop can be followed on a phone, with the same
tool policy on both.

## PHASE 7 — Memory *(done 2026-12-15: FTS5 + Vector/Reranker Hybrid Vault & SQLite Temporal Knowledge Graph per `ADR-0011`)*

1. **Done (`T-6.1`–`T-6.2`, `15b61b5`):** Explicit per-user durable `memories` with typed `category` (`profile | project | session | procedural | general`) and UI filters (`MemoryView.tsx`), lossless SQLite FTS5 BM25 Context Vault (`agent/ctx_index.py`), and `ctx_chunk_meta` line/page citations (`<label>:p.<page>:L<start>-L<end>`).
2. **Done (`ADR-0011`, 2026-12-15):** Hybrid vector+BM25 retrieval via RRF (`ctx_chunk_vec` + OpenAI-compatible `MIYORI_EMBED_BASE` + optional `MIYORI_RERANK_BASE`) preserving page/line citations, and SQLite bi-temporal Knowledge Graph (`agent/memory_graph.py`: `kg_entities`, `kg_facts` with `valid_from`/`valid_to`/`superseded_by`/`as_of`, owner-isolated `memory_graph_add`/`memory_graph_query` tools and `/api/memory/graph*` endpoints).

Exit criterion: an answer cites the exact file and page it came from, and the same
question a week later does not need the file pasted again. *(Verified across BM25, zero-overlap vector retrieval, and temporal graph superseding.)*

## PHASE 8 — Documents *(done 2026-12-16: `T-8.1` `agent/doc_ingest.py` + `docs_srv.py`)*

1. **Done (`T-8.1`):** `agent/doc_ingest.py` parses PDFs (`pypdf`/`fitz`/`pdftotext` + optional `MIYORI_DOC_PARSER_URL` for MinerU/Docling), `.docx` (page breaks & tables), `.pptx` (slides), `.xlsx` (sheets), and scanned images with canonical `--- Page N ---` markers into `ctx_index` (`<label>:p.<page>:L<start>-L<end>`), plus `doc_ingest` agent tool, `ctx_index` rich-doc auto-routing, and `POST /api/docs/ingest`.
2. **Done:** OCR pipeline supports `MIYORI_OCR_URL` (PaddleOCR HTTP), `MIYORI_OCR_VISION_BASE` (`seppia :8003` Vision-OCR fallback), and local `rapidocr`/`tesseract` with explicit non-silent markers when unconfigured.
3. **Done:** `config/mcp/miyori_mcp/docs_srv.py` adds `doc_parse` and `doc_ocr` FastMCP wrappers over `DOCS_PARSER_URL` / `DOCS_OCR_URL` / `MEDIA_BASE` + `pypdf` / `MarkItDown`.

Exit criterion: a 300-page scan is searchable with page-accurate citations. *(Verified in `tests/test_doc_ingest_phase8.py`.)*

## PHASE 9 — Voice *(done 2026-12-16: `T-9.1` `agent/voice.py` + `/api/voice/*` + barge-in & `MorphOrb`)*

1. **Done (`T-9.1`):** `POST /api/voice/turn` runs voice sessions through the exact same `core.run_turn` loop, tools, and 524K policy as text (`agent/voice.py`, `agent/app.py`).
2. **Done:** Opt-in `qwen3-asr` and `qwen3-tts` catalog profiles (`config/miyori/profiles.json`, `MIYORI_ASR_BASE` / `MIYORI_TTS_BASE`) with seamless browser Web Speech / `MediaRecorder` fallback.
3. **Done:** Barge-in cancellation (mic/submit interrupts active playback), sentence-chunked TTFA (`split_sentences`), latency telemetry (`asr_ms`, `agent_ms`, `tts_ms`, `ttfa_ms`, `total_ms`), and voice-reactive `MorphOrb` (`listening` mode).

Exit criterion: a spoken question gets a spoken answer in under two seconds to first
audio, on the same tools and the same policy as text. *(Verified in `tests/test_voice_phase9.py` with measured latency budget.)*

## PHASE 10 — Content *(done 2026-12-15: `GPU 2` Media Router `:8180` + `mcp-comfy :9102` + `variants: 1..4`)*

1. **Done (`T-1.11`, `Phase 10`):** Image (`flux2-klein`, `z-image-turbo`, `variants: 1..4` via `seed + i`), video (`minimax-h3`, `wan2.2-a14b`/`5b`), and `2x`/`4x` upscale generation on `GPU 2` via unified `media_router :8180` and `mcp-comfy :9102`; Miyori Studio `CreateStudioView.tsx` supports `:8180` router controls and multi-variant selection.
2. Workflow templates as data, one call per asset, results saved cleanly into `workspace/media/`.

Exit criterion: "make me three variants" produces three files the agent can then edit,
with the workflow named in the transcript. *(Verified live 2026-12-15 under `member` role.)*


## Non-goals

- Becoming a hosted service.
- A plugin marketplace.
- Replacing the inference engine: Miyori drives engines, it does not implement one.
