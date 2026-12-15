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
| 5 | `systemd` units (`miyori-*` + `miyori-web.service`) installed on `hardpro-llm` | **done 2026-12-15 (`T-1.2`)** — all 4 `enabled` + `active` (`Linger=yes`), restart & physical host power-cycle auto-recovery verified |
| 6 | `miyori-model check` wired as pre-flight gate in the service start path | **done 2026-12-13 (`T-1.2`)** — `ExecStartPre` in `miyori-agent.service` |
| 7 | Context policy validated end-to-end against live `seppia` (`512K` & `1M` refusal test) | **done 2026-12-13 (`T-1.3`)** — live `:9444` refusal + live `:8003` (`512K`) & `:8013` (`1M`) parity verified |

Exit criterion: after a reboot, `web/`, `agent`, `hub`, `gateway`, and `seppia` come up from `miyori-repo` without manual commands; `T-1.3` refusal check and Linux `pytest` pass.

Per `ADR-0010` (2026-12-13), **Miyori Studio (`web/`) + FastAPI `agent/`** is the settled core stack; LibreChat (`config/librechat/`) is retained only as an optional historical template.

## PHASE 2 — Durable sessions *(core shipped 2026-12-13: `T-2.1` + `T-2.2`; remaining: Temporal multi-worker / subagent concurrency)*

1. **Done (`T-2.1`, `328f211`):** Durable SQLite `turns` table, immutable terminal states, startup `"interrupted"` recovery, and graceful lifespan shutdown (`cancel_all_active_turns()`).
2. **Done (`T-2.2`, `328f211`):** Cooperative `cancel_turn` API, `anyio.CancelScope(shield=True)` ASGI disconnect handling, synthetic tool-pair replies, and frontend cancel propagation.
3. **Open:** Temporal workflows for multi-day durable orchestration and bounded subagent concurrency (`ADR-0008`).

Exit criterion: kill the agent mid-turn; on restart the session shows a terminal
state, never a hung "working". *(Local SQLite exit criterion verified 2026-12-13.)*

## PHASE 3 — Tools and MCP hardening *(approvals & MCP health shipped 2026-12-13: `T-3.1` + `T-3.2`; remaining: ToolHive + skills versioning)*

1. **Done (`T-3.1`, `e14ee6a`):** Per-tool risk classification (`read`/`write`/`dangerous`), `permission_mode="ask"`, fail-closed approval flow (`/api/approvals*`), and `ApprovalDialog.tsx` in Miyori Studio.
2. **Done (`T-3.2`, `0aba1a9`):** Non-destructive `health_probe()`, transport-only circuit breaker (`closed`/`open`/`half_open`), secret-redacted 200-entry call log, `/api/mcp/{status,logs,reset}`.
3. **Open:** Third-party MCP server sandboxing (ToolHive) and git-subtree skills versioning.

Exit criterion: a malicious MCP server cannot read files outside the workspace, and
every consequential tool call is in the log.

## PHASE 4 — Observability *(done 2026-12-15: `T-4.1` + `T-4.2`)*

1. **Done (`T-6.3`, `T-4.1`):** Prometheus `/metrics`, live `seppia /v1/stats`, NVML GPU telemetry, `/proc/stat` snapshots (`agent/telemetry.py`), W3C `traceparent` (`web/` -> `proxy` -> `agent` -> `seppia`/MCP), secret-redacted `MIYORI_TURN_LOG`, OTLP/HTTP trace export (`Jaeger :4318/:16686`), `>3%` direct decode regression alert (`MIYORI_BASELINE_DECODE_TPS`), provisioned Prometheus (`:9091`) + Grafana (`:3001` via `/grafana/`), and `config/grafana/miyori-observability.json`.
2. **Done (`T-4.2`):** Benchmark CLI (`bin/miyori-bench.py`) emitting dated median + p95 JSON/Markdown reports and failing (`exit 2`) on regression above threshold.

Exit criterion: a regression above 3% on the direct path is visible in a dashboard
without reading logs. *(Verified live 2026-12-15.)*

## PHASE 5 — Multi-device access *(done 2026-12-15: `T-5.1` outbound HTTP long-poll)*

1. **Done (`T-5.1`):** Outbound HTTP long-polling Device Agent (`agent/devices.py` + `bin/miyori-device.py` over `httpx`, zero inbound device ports), cryptographic pairing codes, SHA-256 per-device Bearer tokens, capability manifest, strict `--root` symlink/traversal sandbox, and `device_exec` (`list_dir`, `read_file`, `write_file`, `run_shell`).

Exit criterion: a laptop behind NAT runs a command and transfers a file through the
workspace without opening a port. *(Verified live 2026-12-15 across Windows <-> `hardpro-llm`.)*

## PHASE 6 — Frontend *(Miyori Studio PWA: Next.js 15 + `@assistant-ui/react`, `T-6.1`–`T-6.3` live behind `:8775`)*

1. **Done (`T-6.1`–`T-6.3`, `T-1.2`, `3dc5c6e`):** `web/` deployed on `hardpro-llm` (`miyori-web.service` `:8080` behind `:8775`) with RU/EN UI, multi-user auth isolation, sessions, projects + `/build` preview/ZIP, 10-section Settings Center & Rudex Studio, Recharts/Mermaid visuals (SVG preservation verified live), Telemetry HUD, and responsive `375px` mobile layout.
2. **Open:** Optional typed MCP Apps widgets (no model-generated JS executed).

Exit criterion: a session started on desktop can be followed on a phone, with the same
tool policy on both.

## PHASE 7 — Memory *(citations & categories done 2026-12-15; remaining: semantic embeddings/reranker + temporal graph)*

1. **Done (`T-6.1`–`T-6.2`, `Phase 7`):** Explicit per-user durable `memories` with typed `category` (`profile | project | session | procedural | general`) and UI filters (`MemoryView.tsx`), lossless SQLite FTS5 BM25 Context Vault (`agent/ctx_index.py`), and `ctx_chunk_meta` line/page citations (`<label>:p.<page>:L<start>-L<end>`).
2. **Open:** Semantic vector retrieval (`Qwen3-Embedding` + `Qwen3-Reranker`) and temporal knowledge graph (`Hindsight` / `Cognee` / `Graphiti`).

Exit criterion: an answer cites the exact file and page it came from, and the same
question a week later does not need the file pasted again.

## PHASE 8 — Documents *(MinerU + PaddleOCR + Docling)*

1. PDF and office ingestion with page references; MinerU primary, Docling as the check.
2. OCR and layout for scans; PaddleOCR.
3. The `docs` MCP sidecar becomes a FastMCP wrapper over these, not a converter library.

Exit criterion: a 300-page scan is searchable with page-accurate citations.

## PHASE 9 — Voice *(Pipecat + Qwen3-ASR/TTS)*

1. Realtime voice session through the same agent, not a second brain.
2. ASR and TTS as catalog profiles, started on demand like vision.
3. Barge-in, cancellation and a hard latency budget measured before it ships.

Exit criterion: a spoken question gets a spoken answer in under two seconds to first
audio, on the same tools and the same policy as text.

## PHASE 10 — Content *(done 2026-12-15: `GPU 2` Media Router `:8180` + `mcp-comfy :9102` + `variants: 1..4`)*

1. **Done (`T-1.11`, `Phase 10`):** Image (`flux2-klein`, `z-image-turbo`, `variants: 1..4` via `seed + i`), video (`minimax-h3`, `wan2.2-a14b`/`5b`), and `2x`/`4x` upscale generation on `GPU 2` via unified `media_router :8180` and `mcp-comfy :9102`; Miyori Studio `CreateStudioView.tsx` supports `:8180` router controls and multi-variant selection.
2. Workflow templates as data, one call per asset, results saved cleanly into `workspace/media/`.

Exit criterion: "make me three variants" produces three files the agent can then edit,
with the workflow named in the transcript. *(Verified live 2026-12-15 under `member` role.)*


## Non-goals

- Becoming a hosted service.
- A plugin marketplace.
- Replacing the inference engine: Miyori drives engines, it does not implement one.
