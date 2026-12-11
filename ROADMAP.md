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
| 2 | Three-way benchmark: raw model / Miyori agent / agent through an external UI | A+B measured 2026-12-10; **C unblocked** — `config/librechat/docker-compose.yml` is in-tree, digest-pinned and loopback-only (T-1.7 rules), so the container side is a config review, not an install |
| 3 | MCP transport comparison (stdio vs persistent HTTP) | measured 2026-12-10: 0.044 ms vs 0.462 ms per warm call; the decision is operational, ADR-0004 stands until it is written |
| 4 | End-to-end run against a real local model from this tree; record TTFT, prefill, decode, VRAM | open; may be closed by item 2 |
| 5 | `systemd` units installed and verified across a reboot, including engine autostart for profiles marked `autostart: true` | open |
| 6 | `miyori-model check` used as a pre-flight gate in the service start path | open |
| 7 | Context policy validated against a real engine: a request over the ceiling is refused by the platform, and the engine agrees on `max_model_len` | open |

Exit criterion: after a reboot, chat and agent work without a manual command; a dated
benchmark report exists under `docs/benchmarks/`; the platform and the engine report
the same context ceiling.

Explicitly deferred until items 1–3 report: choosing between the bundled UI and an
external client, and changing the MCP transport (ADR-0004 stays as is until then).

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

## PHASE 6 — Frontend

1. A proper web app (Next.js or similar) over the existing APIs: sessions, tasks,
   diffs, terminals, GPU panel.
2. Widget registry with typed inputs/outputs; no model-generated JS in the app.
3. Mobile-usable layout and reconnect to a running session.

Exit criterion: a session started on desktop can be followed on a phone.

## PHASE 7 — Memory and documents

1. Retrieval over project files with citations.
2. Document ingestion (PDF/DOCX) with page references.
3. Memory categories: profile, project, session, procedural.

Exit criterion: an answer cites the exact file and page it came from.

## Non-goals

- Becoming a hosted service.
- A plugin marketplace.
- Replacing the inference engine: Miyori drives engines, it does not implement one.
