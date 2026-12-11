# ADR-0005 - LibreChat is the UI; the loop stays in Miyori

- Date: 2026-12-11
- Status: accepted
- Supersedes: D15 (the UI decision waits for 0.2 numbers), the topology A/B framing
  in `docs/02-ORCHESTRATION.md`

## Context

Three facts changed the picture on 2026-12-11:

1. **The maintainer rejected Open WebUI outright** — it is the incumbent UI on the rig
   today, and it is not kept. This is a product decision, made before the measurement,
   and it is the maintainer's to make.
2. **The rig stack is already built around LibreChat**: `config/librechat/` carries a
   complete compose file, a pinned image digest, a config that validates under
   `docker compose config -q`, and loopback-only ports. Nothing has to be written; it
   has to be narrowed.
3. **D11 already says what the split must be**: an external UI never owns agent state,
   tools or the loop, and swapping the UI must not require touching the core. The
   original `librechat.yaml` violated that invariant: it declared the `agents` endpoint,
   the whole MCP fleet, tool approval and `modelSpecs` that ran the loop inside
   LibreChat. That is topology A, and it makes the UI a foundation instead of a client.

The agent is being built now, on the chosen qwen4-35b engine configuration. A UI that
also owns the loop would give one turn two tool policies, two histories and two context
budgets — the failure D11's invariant exists to prevent.

## Decision

1. **LibreChat is the only UI.** It serves chat, sessions, files, mobile PWA and
   rendering. Open WebUI is retired from the rig.
2. **The loop is Miyori's agent**, reached as an OpenAI-compatible custom endpoint
   (`miyori-agent` on `:9444`). No `agents` endpoint, no `mcpServers`, no `modelSpecs`
   running a loop, no tool approval inside LibreChat.
3. **Tools and policy live in the agent.** What the model can call is decided by
   `agent/tools.py`, the MCP client and the profile catalog — one place, testable, and
   the same for every client including a phone.
4. **LibreChat gets no MCP servers.** The fleet in `config/mcp/` feeds the agent, not
   the UI. `librechat.yaml` keeps two custom endpoints: local `Miyori` and the paid
   `Miyori Review` lane through LiteLLM.
5. **The staged interface in the compose stack is gone with the `agents` endpoint**:
   no agent builder in the UI, `interface.agents: false`.

## Alternatives

- **Open WebUI.** Rejected by the maintainer. On the technical side it also fails the
  same test as A: orchestration is not native, and the MCP story is a proxy in front of
  a UI that was not designed for tool policy.
- **Topology A (LibreChat owns the loop).** It works and it is fewer hops, but it moves
  tool policy, approvals and history into a config file owned by a third party, and it
  contradicts D11. Rejected.
- **Topology B (OpenClaw owns the loop).** Adds a process, a hop and a second config
  surface, for a loop we are already writing. Rejected.
- **The Phase 6 bespoke web app.** Still the long-term option, but it is months of work
  for what LibreChat renders today. Deferred, not cancelled — and it is a UI-only
  exercise, because the API it would talk to is the one this ADR writes down.

## Consequences

- **Scenario C changes meaning.** It is no longer the measurement that decides the UI.
  It becomes a baseline and a regression check: agent leg and UI overhead recorded so a
  later change can be compared against them. `T-1.5C` keeps its run, loses its gate.
- **The fleet needs a new consumer.** The MCP sidecars are streamable HTTP; our agent is
  stdio-only (ADR-0004). With LibreChat no longer holding the fleet, the agent is the
  only consumer left. T-1.6 measured the transport as irrelevant to latency (0.044 ms
  vs 0.462 ms against a 1.7-2.1 s model call), so the choice is operational: either the
  agent gains a streamable-HTTP client (T-3.4), or the sidecars move to stdio under the
  agent. Until one of those lands, the agent sees only the stdio entries in
  `config/mcp/servers.json`.
- **Approvals move.** Tool approval is no longer a UI feature; it becomes T-3.1
  (per-tool permissions) in the agent. The UI cannot be the approval surface, because a
  phone client would bypass it.
- **`agent/ui.html` survives as the zero-build fallback** — no container, no Node, one
  file served by the agent itself. It is not a competing product; it is what runs when
  the stack is down.
- **What must be re-checked:** that LibreChat's custom endpoint streams what the agent
  emits (`stream: true`, tool-call deltas are the agent's business), that the review
  lane still routes through LiteLLM, and that a fresh clone's compose file no longer
  starts services nothing uses.
