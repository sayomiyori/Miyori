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

## PHASE 2 — Durable sessions

1. Persist in-flight turns so a restart resumes or cleanly fails a task.
2. Task ids and cancellation that survive a client disconnect.
3. Bounded concurrency for subagents (today: single loop, one turn at a time).

Exit criterion: kill the agent mid-turn; on restart the session shows a terminal
state, never a hung "working".

## PHASE 3 — Tools and MCP hardening

1. Per-tool permissions: read-only, write, dangerous; approval for the dangerous set.
2. MCP server registry with health, timeouts and a call log.
3. Isolation for third-party MCP servers (separate user or container).
4. Skills versioning: a skill directory is a git subtree, validated by tests.

Exit criterion: a malicious MCP server cannot read files outside the workspace, and
every consequential tool call is in the log.

## PHASE 4 — Observability

1. Prometheus metrics: requests, tokens, TTFT, tool latency, GPU memory.
2. Structured JSON logs with correlation ids per turn.
3. Benchmark CLI: one command produces a dated report with median and p95.

Exit criterion: a regression above 3% on the direct path is visible in a dashboard
without reading logs.

## PHASE 5 — Multi-device access

1. A device agent (Linux/Windows) that connects outbound; no inbound ports.
2. Pairing, per-device tokens, capability manifest.
3. File transfer and terminal with per-device permissions.

Exit criterion: a laptop behind NAT runs a command and transfers a file through the
workspace without opening a port.

## PHASE 6 — Frontend *(decided: LibreChat is the UI, ADR-0005)*

1. LibreChat as the only UI: custom endpoint to the agent, presets, files, mobile PWA.
   No agent builder, no tool approval, no MCP fleet inside the UI.
2. Parity checks after each UI release: streaming, tool-call rendering, long transcripts,
   file upload round-trip through the agent's workspace.
3. The bespoke web app (Next.js or similar) stays a deferred option over the same API —
   sessions, tasks, diffs, terminals, GPU panel — and is UI-only work, because the loop
   is already behind the endpoint.

Exit criterion: a session started on desktop can be followed on a phone, with the same
number of hops and the same tool policy on both.

## PHASE 7 — Memory and documents

1. Retrieval over project files with citations.
2. Document ingestion (PDF/DOCX) with page references.
3. Memory categories: profile, project, session, procedural.

Exit criterion: an answer cites the exact file and page it came from.

## Non-goals

- Becoming a hosted service.
- A plugin marketplace.
- Replacing the inference engine: Miyori drives engines, it does not implement one.
