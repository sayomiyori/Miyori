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

## PHASE 1 — Model foundation *(in progress)*

Updated 2026-12-10: the order below is the current one; it is driven by two
measurements that must exist before any UI or transport decision.

| # | Item | State |
|---|---|---|
| 1 | Linux verification of the platform layer (`_alive_posix`, `_terminate_posix` on real process groups) | open — POSIX branch has mocks only |
| 2 | Three-way benchmark: raw model / Miyori agent / agent through an external UI | A+B measured 2026-12-10; **C is a baseline now, not a gate** — the UI is decided (ADR-0005), so C records agent leg + UI overhead for regression |
| 3 | MCP transport comparison (stdio vs persistent HTTP) | measured 2026-12-10: 0.044 ms vs 0.462 ms per warm call; the decision is operational, ADR-0004 stands until it is written |
| 4 | End-to-end run against a real local model from this tree; record TTFT, prefill, decode, VRAM | **closed 2026-12-11**: LibreChat -> agent -> seppia streamed and wrote a file through a tool call; the timing numbers land with T-1.5C |
| 5 | `systemd` units installed and verified across a reboot, including engine autostart for profiles marked `autostart: true` | open |
| 6 | `miyori-model check` used as a pre-flight gate in the service start path | open |
| 7 | Context policy validated against a real engine: a request over the ceiling is refused by the platform, and the engine agrees on `max_model_len` | engine side confirmed live (`max_model_len: 524288`); the refusal test is open |

Exit criterion: after a reboot, chat and agent work without a manual command; a dated
benchmark report exists under `docs/benchmarks/`; the platform and the engine report
the same context ceiling.

Decided on 2026-12-11, ahead of the measurements: **LibreChat is the UI and Miyori's
agent owns the loop** (ADR-0005). The transport question is now sharper, not closed —
with the UI no longer holding the MCP fleet, the agent is its only consumer (T-3.4).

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

## PHASE 4 — Observability *(OTel + Prometheus + Grafana + Langfuse)*

1. Prometheus metrics: requests, tokens, TTFT, tool latency, GPU memory.
2. Structured JSON logs with correlation ids per turn; OTel traces across UI → agent →
   engine.
3. Langfuse for prompt/trace review; Grafana dashboards for the rig.
4. Benchmark CLI: one command produces a dated report with median and p95.

Exit criterion: a regression above 3% on the direct path is visible in a dashboard
without reading logs.

## PHASE 5 — Multi-device access *(OpenClaw gateway, ADR-0008)*

1. A device agent (Linux/Windows) that connects outbound; no inbound ports.
2. Pairing, per-device tokens, capability manifest.
3. File transfer and terminal with per-device permissions.

Exit criterion: a laptop behind NAT runs a command and transfers a file through the
workspace without opening a port.

## PHASE 6 — Frontend *(Next.js + AI SDK 7.1 + MCP Apps, ADR-0008)*

1. The workspace app: sessions, tasks, diffs, terminals, GPU panel, mobile layout.
2. MCP Apps for typed widgets; no model-generated JS in the app.
3. LibreChat stays only as the bench UI until the app covers its three jobs: streaming
   chat, transcripts, file round-trip.

Exit criterion: a session started on desktop can be followed on a phone, with the same
tool policy on both.

## PHASE 7 — Memory *(Hindsight + Cognee)*

1. Retrieval over project files with citations; Qwen3-Embedding + Qwen3-Reranker.
2. Memory categories: profile, project, session, procedural.
3. Temporal knowledge graph (Graphiti or the Cognee graph) once the flat memory works.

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
