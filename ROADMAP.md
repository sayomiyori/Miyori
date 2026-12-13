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

## PHASE 1 — Model foundation & rig cutover *(in progress)*

Updated 2026-12-13 (`ADR-0010`): Phase 1 verification & cutover completed (`T-1.2` user systemd cutover with `Linger=yes` & `ExecStartPre`, `T-1.3` 512K/1M live parity + refusal, `T-1.4`–`T-1.9`, `T-3.5` live Vision, `T-6.1`–`T-6.3`, `3dc5c6e` Mermaid QA; Linux `157 passed, 2 skipped`, Windows `155 passed, 4 skipped`). Only physical box reboot awaits a maintenance window.

| # | Item | State |
|---|---|---|
| 1 | Linux verification of the platform layer (`_alive_posix`, `_terminate_posix` on real process groups) | **done 2026-12-10 (`T-1.4`)** — 56 passed + 17/17 runtime checks; full Linux suite verified (`157 passed, 2 skipped`, 2026-12-13) |
| 2 | Benchmark: raw model / Miyori agent (`T-1.5` A+B + post-`T-1.9`) | **done 2026-12-12** — `benchmarks/0.2/ab-three-way.md` & `t19-after-ab.md`; LibreChat Scenario C closed (`ADR-0010`) |
| 3 | MCP transport comparison (`stdio` vs persistent `Streamable-HTTP`) | **done 2026-12-10 (`T-1.6`)** & adopted **2026-12-12 (`ADR-0009`, `T-1.9`)** |
| 4 | End-to-end run against a real local model from this tree | **done 2026-12-11 (`T-1.1`)** + **2026-12-12 (`T-1.9`)** |
| 5 | `systemd` units (`miyori-*` + `miyori-web.service`) installed on `hardpro-llm` | **done 2026-12-13 (`T-1.2`)** — all 4 `enabled` + `active` (`Linger=yes`), restart verified *(physical reboot deferred)* |
| 6 | `miyori-model check` wired as pre-flight gate in the service start path | **done 2026-12-13 (`T-1.2`)** — `ExecStartPre` in `miyori-agent.service` |
| 7 | Context policy validated end-to-end against live `seppia` (`512K` & `1M` refusal test) | **done 2026-12-13 (`T-1.3`)** — live `:9444` refusal + live `:8003` (`512K`) & `:8013` (`1M`) parity verified |

Exit criterion: after a reboot, `web/`, `agent`, `hub`, `gateway`, and `seppia` come up from `miyori-repo` without manual commands; `T-1.3` refusal check and Linux `pytest` pass.

Per `ADR-0010` (2026-12-13), **Miyori Studio (`web/`) + FastAPI `agent/`** is the settled core stack; LibreChat (`config/librechat/`) is retained only as an optional historical template.

## PHASE 2 — Durable sessions *(engine: Temporal, ADR-0008)*

1. Persist in-flight turns so a restart resumes or cleanly fails a task — Temporal
   workflows, not a hand-rolled queue.
2. Task ids and cancellation that survive a client disconnect.
3. Bounded concurrency for subagents (today: single loop, one turn at a time).

Exit criterion: kill the agent mid-turn; on restart the session shows a terminal
state, never a hung "working".

## PHASE 3 — Tools and MCP hardening *(FastMCP + ToolHive, ADR-0008)*

1. Per-tool permissions: read-only, write, dangerous; approval for the dangerous set.
2. MCP servers rewritten on FastMCP; registry with health, timeouts and a call log.
3. Isolation for third-party MCP servers — ToolHive, not a shared compose file.
4. Skills versioning: a skill directory is a git subtree, validated by tests.

Exit criterion: a malicious MCP server cannot read files outside the workspace, and
every consequential tool call is in the log.

## PHASE 4 — Observability *(partial live: `agent/telemetry.py` + Prometheus `/metrics`; remaining: OTel + Grafana + Langfuse)*

1. **Done (`T-6.3`):** Prometheus `/metrics`, live `seppia /v1/stats`, NVML GPU telemetry, and `/proc/stat` snapshots (`agent/telemetry.py`).
2. **Open:** Structured JSON logs with correlation ids per turn; OTel traces across `web/` → `agent` → `seppia`.
3. **Open:** Langfuse for prompt/trace review; Grafana dashboards for the rig.
4. **Open:** Benchmark CLI (`T-4.2`) emitting dated median and p95 reports.

Exit criterion: a regression above 3% on the direct path is visible in a dashboard
without reading logs.

## PHASE 5 — Multi-device access *(OpenClaw gateway, ADR-0008)*

1. A device agent (Linux/Windows) that connects outbound; no inbound ports.
2. Pairing, per-device tokens, capability manifest.
3. File transfer and terminal with per-device permissions.

Exit criterion: a laptop behind NAT runs a command and transfers a file through the
workspace without opening a port.

## PHASE 6 — Frontend *(Miyori Studio PWA: Next.js 15 + `@assistant-ui/react`, `T-6.1`–`T-6.3` live behind `:8775`)*

1. **Done (`T-6.1`–`T-6.3`, `T-1.2`, `3dc5c6e`):** `web/` deployed on `hardpro-llm` (`miyori-web.service` `:8080` behind `:8775`) with RU/EN UI, multi-user auth isolation, sessions, projects + `/build` preview/ZIP, 10-section Settings Center & Rudex Studio, Recharts/Mermaid visuals (SVG preservation verified live), Telemetry HUD, and responsive `375px` mobile layout.
2. **Open:** Optional typed MCP Apps widgets (no model-generated JS executed).

Exit criterion: a session started on desktop can be followed on a phone, with the same
tool policy on both.

## PHASE 7 — Memory *(partial live: FTS5 Context Vault + explicit `memories`; remaining: Hindsight / Cognee + Qwen3-Embedding/Reranker)*

1. **Done (`T-6.1`–`T-6.2`):** Explicit per-user durable `memories` (`agent/store.py`) and lossless SQLite FTS5 BM25 Context Vault (`agent/ctx_index.py`: `ctx_search`, `ctx_index`, `ctx_stats`).
2. **Open:** Retrieval over project files with page/line citations (`Qwen3-Embedding` + `Qwen3-Reranker`), memory categories, and temporal knowledge graph (`Hindsight` / `Cognee` / `Graphiti`).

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

## PHASE 10 — Content *(ComfyUI 0.47 + Comfy-MCP)*

1. Image and video generation on card 2 through Comfy-MCP.
2. Workflow templates as data, one call per asset, results into the workspace.

Exit criterion: "make me three variants" produces three files the agent can then edit,
with the workflow named in the transcript.


## Non-goals

- Becoming a hosted service.
- A plugin marketplace.
- Replacing the inference engine: Miyori drives engines, it does not implement one.
