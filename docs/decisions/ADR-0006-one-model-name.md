# ADR-0006 - One model name; capabilities live behind the agent

- Date: 2026-12-11
- Status: accepted
- Related: D11 (the core owns the loop), ADR-0005 (LibreChat is the UI)

## Context

The first working rig exposed three endpoints in the menu: `Miyori Local` (engine
direct), `Miyori Agent` (the loop) and `Miyori Review` (the paid lane). That is a
configuration menu, not a product. The person in the chat does not want to choose a
backend; they want to talk to one assistant that is always on and always has its tools.

Two more facts force the shape:

1. **The agent must run on the server, always.** Nothing from this project is hosted on
   a Windows machine. Windows edits, runs the tests and validates compose files; the
   service runs on the rig. An agent that only runs while a laptop is awake is not a
   capability, it is a demo.
2. **Vision and review are not models the user picks.** They are things the assistant
   does: a second opinion on a patch, a look at an image. A menu entry per backend makes
   the user responsible for routing, and it makes every client — phone, desktop, a
   script — responsible too.

## Decision

1. **One model id in the menu: `miyori-agent`.** LibreChat declares one custom endpoint
   that points at the agent. There is no engine-direct entry and no review entry.
2. **The agent is always running on the server**, as a service, not as a terminal the
   maintainer keeps open. If it is down, the UI shows a broken endpoint — which is the
   correct, visible failure.
3. **Capabilities are tools, not endpoints.** The review lane is reachable through
   `ask_model(model="qwen4-review", prompt=...)`; vision goes through the media sidecar
   and the same tool once a vision profile exists. The catalog is the routing table, the
   agent is the router, and the UI never learns that there is more than one engine.
4. **The review lane keeps its own profile** (`qwen4-review`, backend `external`, base at
   LiteLLM) so the routing is data, not code. Adding a model to the catalog adds a
   capability; it does not add a menu entry.

## Alternatives

- **One endpoint per backend (what the first pass shipped).** Rejected: it makes routing
  the user's job, multiplies the config surface per client, and puts the paid lane one
  careless click away in every session.
- **LibreChat's `modelSpecs` as the capability switch.** Rejected by ADR-0005 for the
  same reason: the UI would own tool policy, and a phone client would bypass it.
- **Hard-coding the reviewer into the agent loop.** Rejected: the catalog already exists,
  and a review model that cannot be swapped without a deploy is a worse version of the
  same idea.

## Consequences

- `librechat.yaml` keeps one custom endpoint and one preset. `ENDPOINTS=custom` stays, so
  the built-in providers never appear.
- The agent's tool belt grows `ask_model`; it is registered from the catalog, so an
  unknown profile is a tool error with a name, not a crash.
- Deployment is a systemd unit on the rig (`examples/systemd/miyori-agent.service`), and
  the bench is only ever a test harness. The Windows stack that exists today is for
  testing the UI against the rig, nothing else.
- A capability that needs a model with no profile — vision, today — is a named gap, not a
  menu entry that fails at request time.
- The measurement question changes shape: C measures one path (UI → agent → engine), not
  three scenarios competing for the menu.
