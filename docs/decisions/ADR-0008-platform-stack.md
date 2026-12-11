# ADR-0008 — the platform stack: OpenClaw gateway, PydanticAI + Temporal, Next.js UI

- Date: 2026-12-11
- Status: accepted
- Supersedes: ADR-0005 (LibreChat as the only UI), the OpenClaw retirement in D17
- Keeps: ADR-0006 (one model id; capabilities behind the agent), ADR-0002 (512K policy)

## Context

Two stacks were on the table and they did not match:

- **What this tree runs today**: LibreChat as the UI, a hand-written FastAPI loop in
  `agent/core.py`, a stdlib gateway, hand-rolled MCP sidecars, SQLite sessions.
- **The maintainer's priority set** (notes, 2026-12-11): OpenClaw as gateway and device
  layer, **PydanticAI + Temporal** for orchestration and durability, **Next.js + AI SDK
  7.1 + MCP Apps** for the front-end, OpenCode + Codex CLI for coding, MinerU +
  PaddleOCR + Docling for documents, Hindsight + Cognee for memory, Pipecat + Qwen3
  ASR/TTS for voice, ComfyUI + Comfy-MCP for generation, FastMCP + ToolHive for tools,
  Playwright MCP for browsing, git-based SKILL.md, OTel + Prometheus + Grafana + Langfuse
  for observability, and our own CPU-side GPU resource manager.

The second one is the target. It is also the one with a durable-workflow story, a real
UI framework, a memory layer and observability — none of which the first one has.

Pins were checked against the GitHub API on 2026-12-11: PydanticAI v2.80.0, Temporal
v1.32.3, Cognee v1.6.12, FastMCP v4.2.8, MinerU 4.4.4, PaddleOCR v3.8.0, OpenCode v2.5.1,
ToolHive v0.78.1, Docling v2.158.0, Playwright MCP v0.0.87, Pipecat v1.18.0, LiveKit
agents 1.9.2, Hindsight (`hindsightai/hindsight`). The notes are current; three pins were
one patch behind and are corrected in `docs/08-STACK-BOM.md`.

## Decision

1. **OpenClaw is the gateway and the device layer.** D17 retired the old *deployment*;
   it did not settle the gateway question. OpenClaw returns for devices, channels and
   the outbound connection model. `gateway/gateway.py` stays as a thin local fallback,
   not the plan.
2. **PydanticAI owns the loop; Temporal owns durability.** `agent/core.py` becomes an
   adapter: the tools, the catalog, the context policy and the session store survive,
   the hand-written turn loop does not. A turn that outlives a restart is Temporal's
   job, not ours.
3. **Next.js + AI SDK 7.1 + MCP Apps is the front-end.** LibreChat is demoted to two
   jobs: the bench UI while the real one is built, and a compatibility check. ADR-0005's
   boundary survives the swap — the UI still owns no loop, no tools, no approvals.
4. **One model id stays.** ADR-0006 is untouched: `miyori-agent`, capabilities behind it.
5. **Tools move to FastMCP and ToolHive.** The hand-rolled sidecars were prototypes.
   Isolation is a runtime concern, not a compose file.
6. **Memory, voice, documents and observability are first-class subsystems**, not later
   ideas: Hindsight/Cognee, Pipecat/Qwen3, MinerU/PaddleOCR/Docling, OTel/Prometheus/
   Grafana/Langfuse.
7. **The engine and the resource manager stay ours.** seppia on 8003 and
   `models/registry.py` (catalog, GPU pinning, eviction, VRAM) are the parts the priority
   set does not replace and does not compete with.

## Alternatives

- **Keep LibreChat as the product UI.** Rejected: it is a chat client, not a workspace,
   and the target has sessions, tasks, diffs, terminals and a GPU panel in one app.
- **Keep the hand-written loop.** Rejected: no durability, no typed agents, no workflow
  primitives — every one of those would be rebuilt badly.
- **Hatchet instead of Temporal.** Kept as the alternative in the notes; Temporal wins on
  maturity and on being the thing other people have already broken in.
- **Docling instead of MinerU, Cognee instead of Hindsight, LiveKit instead of Pipecat,
  faster-whisper instead of Qwen3-ASR.** All kept as the second opinion in the BOM. None
  is decided by argument; each gets measured when its phase starts.

## Consequences

- The current LibreChat configuration is a **stopgap**, and its config surface stays
  small on purpose so deleting it later is cheap.
- `agent/core.py` shrinks to an adapter; the tests that pin the loop's behaviour move to
  the PydanticAI agent, and the tools keep their tests unchanged.
- The MCP sidecars are marked prototypes. Do not extend them; rewrite on FastMCP.
- Two new services appear on the rig (Temporal, OpenClaw) and two more later (memory,
  voice). Ports and units go into `docs/08-STACK-BOM.md` as they land, not before.
- ROADMAP phases are re-cut: durability and gateway first, then UI, then documents and
  memory, then tools, then voice and content, then observability.
