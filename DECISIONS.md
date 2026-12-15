# DECISIONS.md — architecture decision record index

Two kinds of records live here:

- **ADR-NNNN** — a contested architectural choice with alternatives, in its own file
  under `docs/decisions/`. Earlier pre-repo discovery ADRs (`ADR-0001..0006` in the Dec 9
  local workspace) were consolidated into this single series (`ADR-0007` is intentionally
  unused).
- **D-NN** — a product or process decision that does not need a full ADR. Short,
  dated, with consequences. Numbering continues from the private project history, so
  the series starts at D11 on purpose: D1–D10 were packaging decisions taken before
  this repository existed.

## ADRs

| ADR | Decision | Status | Date |
|---|---|---|---|
| [0001](docs/decisions/ADR-0001-flat-packages.md) | Flat top-level packages, run from the repository root | accepted | 2026-12-09 |
| [0002](docs/decisions/ADR-0002-context-512k.md) | Platform context default is 512K; profiles may declare a larger ceiling | accepted | 2026-12-09 |
| [0003](docs/decisions/ADR-0003-no-proxy-on-direct-path.md) | No additional process on the direct path; the trace proxy is opt-in | accepted | 2026-12-09 |
| [0004](docs/decisions/ADR-0004-stdio-mcp-first.md) | MCP over stdio first; HTTP transport raises a clear error | **superseded by 0009** | 2026-12-09 |
| [0005](docs/decisions/ADR-0005-librechat-is-the-ui.md) | LibreChat is the only UI; the loop, tools and approvals stay in Miyori's agent | **superseded by 0008** — the boundary survives, the UI changes | 2026-12-11 |
| [0006](docs/decisions/ADR-0006-one-model-name.md) | One model id in the menu; review and vision are the agent's tools | accepted | 2026-12-11 |
| [0008](docs/decisions/ADR-0008-platform-stack.md) | Platform stack: OpenClaw gateway, PydanticAI + Temporal, Next.js UI, FastMCP + ToolHive, memory, voice, OTel | **partially superseded by 0010** (future phases kept) | 2026-12-11 |
| [0009](docs/decisions/ADR-0009-streamable-http-mcp-and-single-gpu-vision.md) | Streamable-HTTP MCP (`Obscura --slim`), native `seppia` Vision on `GPU 0`, and strict `GPU 1` exclusion | accepted | 2026-12-12 |
| [0010](docs/decisions/ADR-0010-settled-stack-and-source-of-truth.md) | Settled Dec 12 stack (Miyori Studio PWA + FastAPI core + FTS5 Vault), single source of truth, and legacy `hardpro-*` cutover boundary | accepted | 2026-12-13 |
| [0011](docs/decisions/ADR-0011-lean-native-phase-closures.md) | Lean Miyori-native closures for Phases 2, 3, 6, and 7 (SQLite workflows & KG, hardened Docker MCP, git/subtree skills, typed MCP widgets, hybrid BM25+vector retrieval; Langfuse optional) | accepted | 2026-12-15 |

## D-series

| D | Decision | Date | Status |
|---|---|---|---|
| D11 | Miyori is both an application and a platform | 2026-12-10 | accepted |
| D12 | One main repository; infrastructure stays outside | 2026-12-10 | accepted |
| D13 | Cross-platform is a goal; Windows is supported and tested | 2026-12-10 | accepted |
| D14 | The 0.2 benchmark measures raw model / agent / external UI | 2026-12-10 | accepted |
| D15 | The UI decision (Q2) waits for 0.2 numbers | 2026-12-10 | **superseded by ADR-0005 / ADR-0008 / ADR-0010** |
| D16 | Pre-publication hardening: CSRF, SSRF pinning, process identity, pinned inputs | 2026-12-11 | accepted |
| D17 | The old `hardpro-*` deployment is retired; the system is rebuilt on the chosen qwen4-35b configuration, and its snapshot is archived, not migrated | 2026-12-11 | accepted |

### D17 — the old deployment is retired, not migrated

**Decision.** The `hardpro-*` services on the rig (`hardpro-agent`, `hardpro-hub`,
`hardpro-gateway`, `hardpro-openwebui`, admin panels and the rest) are not a migration
target. They are frozen and archived. The new system is built on the chosen qwen4-35b
engine configuration, with this repository as its source of truth.

**Why.** Keeping a live predecessor in the picture means every port, unit name and
config path has two owners, and the measurement of the new system keeps inheriting the
old one's assumptions. A rebuild is only a rebuild if the old thing is allowed to be
irrelevant.

**Consequences.** `docs/04-SERVER-FACTS.md` moved to `archive/` as a dated snapshot.
Ports it recorded as taken must be re-checked on the box, not trusted. Anything that
still depends on a `hardpro-*` unit has to be re-pointed at a repo-defined service.
Hardware facts worth keeping (three cards, weights tree) are re-stated where they are
used, not carried as an inherited truth.

**Refined by ADR-0010 (2026-12-13).** On `hardpro-llm`, the legacy CPU production
contour (`hardpro-catalog`, `hardpro-widget`, `hardpro-onec-link`, `hardpro-stage-link`,
`hardpro-ai-control`, `hardpro-ai-control-link`, `hardpro-flowise`) and `GPU 2`
(`hardpro-3d-factory` / ComfyUI) remain live and protected. Only `agent`, `hub`,
`gateway`, and `web/` migrate onto `miyori-*` units (`T-1.2`).

### D11 — Miyori is both an application and a platform

**Decision.** One product with two layers.

- **Core** owns the loop, the agent state, memory, history, tool policy, orchestration,
  model routing, MCP/Skills and the API.
- **App** is our own client of that API.
- **External clients** (LibreChat or any OpenAI-compatible UI) are alternative clients.

**Invariant.** An external UI never owns agent state, tools or the loop. Swapping the
UI must not require touching the core.

**Consequences.** The own loop stays in the target stack; LibreChat becomes an optional
dependency, not a foundation; tool policy must live in Core, not in a UI config; the
API has to expose everything a client legitimately needs, or clients will start
bypassing the core.

### D12 — One main repository

**Decision.** `sayomiyori/miyori` is the single source of truth for code, architecture,
documentation, tests and roadmap.

**Boundary.** Outside: server-specific configuration, secrets, network topology,
research and benchmark repositories.

**Consequences.** One history instead of two projects sharing a name. Configuration has
no place in the tree, so it cannot leak into the product by accident. Documentation
becomes part of the task, not an afterthought.

### D13 — Cross-platform is a goal

**Decision.** Windows is a supported platform for Core, except for tools that require
bash. The Windows PID bug is fixed and covered by tests.

**What changed.** `_alive()` split into `_alive_posix` (signal 0, plus a `/proc` check
for zombies) and `_alive_windows` (`OpenProcess` + `GetExitCodeProcess` via ctypes).
`stop()` no longer calls `os.killpg` on Windows: `_terminate()` dispatches to
`taskkill /PID /T /F`. Process groups use `setsid` on POSIX and
`CREATE_NEW_PROCESS_GROUP` on Windows. `_reap()` collects our own child after
termination.

**Found on Linux.** `os.kill(pid, 0)` also succeeds for a zombie, so a stopped
process looked alive until its parent reaped it: `stop()` waited out the timeout and
`running()` kept stale records. The `/proc/<pid>/stat` state check fixes both.

**Consequences.** The README no longer promises something the code cannot do. Verified
on both platforms: Windows 56 passed, Linux 56 passed plus 17/17 runtime checks,
`stop()` returns in 0.2 s on a real process tree.

### D14 — The 0.2 benchmark has three scenarios

**Decision.** Measure A (raw model), B (Miyori agent) and C (agent through LibreChat as
a client) under identical conditions, and compute overhead B−A and C−B.

**Method.** `experiments/02-three-way/`: `bench_three.py` for A, B and the agent leg of
C through a measuring tap; `ui_bench.py` for the browser leg; LibreChat configured with
the custom endpoint only, never its own agents endpoint.

**Constraint recorded in advance.** LibreChat is a client here, not a second agent. A
run that measures its own loop answers a different question and is not accepted.

**Consequences.** The UI choice gets numbers instead of opinions. Scenario C is two
numbers (agent leg + UI leg) and must be read together.

### D15 — The UI decision waits

**Decision.** Do not replace or delete the bundled UI before 0.2 results exist.

**Consequences.** Both clients stay in place; no cleanup of `agent/ui.html` happens
until the numbers are in.

### D16 — Pre-publication hardening

**Decision.** Before the first public push, seven Medium and five Low audit findings are
fixed, not deferred. The security boundaries become explicit in code:

- **CSRF.** State-changing requests that authenticate with Basic must carry
  `X-Miyori-Request`; a present `Origin` must match the host or `MIYORI_ALLOWED_ORIGINS`.
  Bearer credentials are explicit and exempt. Implemented once in `agent/security.py`
  and called from both services' auth dependency, so a new route cannot forget it.
- **SSRF.** `http_fetch` resolves the host, refuses the request if *any* answer is
  non-public, re-validates every redirect hop, and connects to the validated address
  with SNI kept at the hostname — a second DNS answer cannot move the connection.
  `MIYORI_FETCH_ALLOW` is the only bypass: an exact hostname list, no subdomain
  inheritance, re-checked on every redirect.
- **Process identity.** Launch records the process start time; `stop()` refuses to
  signal when the identity is missing or different. This narrows the pid-reuse window;
  it does not eliminate the verification-to-signal race, and the code says so.
- **Reproducibility.** `constraints.txt` pins the tested versions; the LibreChat image
  is pinned by digest; `.gitignore` covers browser session state and experiment data.

**Consequences.** A deployer must send the CSRF header from non-browser clients that use
Basic auth; Bearer clients are unaffected. Fetching an internal service now requires an
explicit allowlist entry, which is the intended default for a tool that executes model
instructions.

## Adding a decision

1. Contested, with alternatives and trade-offs: copy `docs/decisions/TEMPLATE.md`.
2. Product or process, one paragraph: add a D-entry above, dated.
3. Superseding an ADR means editing its status and writing the replacement — never
   deleting the old record.
