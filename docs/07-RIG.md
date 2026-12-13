# Miyori — agent rig (front-end + orchestration + tools)

> **Historical rig-merge guide (2026-12-11) — partially superseded by `ADR-0009` and `ADR-0010` (2026-12-13).**
> For the current canonical read order, repository map, and live `hardpro-llm` cutover status, start with [PROJECT-MAP.md](../PROJECT-MAP.md) and [CURRENT-STATE.md](../CURRENT-STATE.md).

This tree is the deliverable configuration for the Miyori workspace: a ready front-end,
a model/tool orchestrator, and the MCP tool fleet the agent needs. Nothing here replaces
Miyori's own five processes; it plugs into them.

Read order:

| File | What it decides |
|---|---|
| `docs/08-STACK-BOM.md` | **the approved stack**: exact versions, ports, hosts, what starts what |
| `docs/decisions/ADR-0005-librechat-is-the-ui.md` | the boundary: LibreChat is the UI, the agent owns the loop |
| `docs/decisions/ADR-0006-one-model-name.md` | one model id in the menu; review and vision are the agent's tools |
| `docs/00-STACK.md` | why LibreChat + LiteLLM + MCP fleet, with the evidence |
| `docs/01-WIRING.md` | ports, request paths, tool-latency budget |
| `docs/03-BEFORE-PUSH.md` | what blocks the commit, and every value it needs |
| `docs/05-THINKING.md` | reasoning-model handling on the engine side |
| `docs/06-ONEC-RELAY.md` | 1C relay over the tunnel |
| `config/librechat/librechat.yaml` | the UI: one custom endpoint, no loop, no tools |
| `config/librechat/docker-compose.yml` | the whole stack in one file |
| `config/librechat/.env.example` | every secret, named and blank |
| `config/litellm/litellm.yaml` | API-model routing, fallbacks, cooldowns |
| `config/miyori/profiles.json` | GPU->model catalog defaults (512K policy) |
| `config/miyori/miyori.env.example` | daemon environment |
| `config/mcp/servers.json` | single source of truth for MCP servers |
| `config/mcp/docker-compose.yml` | the fleet stack: five Python sidecars + Obscura, no ports published |
| `config/mcp/` | the sidecars themselves + Dockerfile |
| `experiments/02-three-way/` | the measurement: agent leg through `tap.py`, browser leg, dated report |

Retired material — the A-vs-B orchestration question, the OpenClaw variant, the old
deployment snapshot — lives in `archive/` and is not wired into anything.

Quick start (Linux server, Docker + compose v2):

```bash
cp config/librechat/.env.example config/librechat/.env
cp config/mcp/.env.example     config/mcp/.env
cp config/miyori/miyori.env.example config/miyori/miyori.env
# fill secrets in all three, chmod 600, then
cd config/librechat && docker compose up -d --build     # the UI only
cd config/mcp      && docker compose up -d --build      # the tool fleet
```

Two stacks on purpose: the UI is a client of the agent (ADR-0005) and mounts no MCP
servers; the fleet is the agent's tool surface and publishes nothing. Bringing up the
UI alone is a valid state — that is how it runs while the agent is being built.

The agent UI lands on `http://<host>:8080`; Miyori's gateway keeps `:8775` as the only
public entry and proxies `/` there, so the existing deployment shape does not change.

## Relationship to the core tree

The rig is an overlay, not a fork. `agent/`, `models/`, `hub/`, `gateway/` and
`traceproxy/` stay authoritative for the loop, the switchboard, the panels and the
routing; `config/` adds the front-end, the API router and the MCP fleet around them.
Where both trees name the same thing:

- `config/miyori/profiles.json` mirrors `models/profiles.json`; the core file wins on
  conflict, the rig file carries the deployment defaults (GPU -> model mapping, 512K
  context policy).
- `config/miyori/miyori.env.example` mirrors `examples/miyori.env.example`; the core
  file is the reference, the rig file adds the container-facing values.
- `config/mcp/servers.json` is the single source for MCP server definitions on the rig
  side; `agent/mcp.json` remains the agent's own runtime config (untracked, generated
  by `bin/sync-mcp.sh`).
- `experiments/02-three-way/` is the only harness. Its two legs — agent through
  `tap.py`, browser through LibreChat — are recorded by `run-c.sh` into
  `benchmarks/0.3/`, and the UI overhead is their difference.

## Windows helpers

`bios-power-on.ps1`, `install-tunnel.ps1`, `install-onec-link.ps1` and `onec-tunnel.ps1`
are the Windows-side rig scripts. They are not part of the daemon and are not imported
by any Python module.

## Where each piece runs

Nothing in this repository is *served* from the Windows bench. The bench edits, tests
and validates config; the rig runs. Two different things are called "the agent" in
conversation — keep them apart:

| Word | What it is | Where it runs | Port |
|---|---|---|---|
| **engine** | **seppia** (v0.6.4 cu134, engine of record) — or llama.cpp / vLLM for other profiles: the thing that loads weights and answers `/v1/chat/completions` | rig, one per GPU, started by `bin/miyori-model.py` or a systemd unit | 8003 (35B-A3B, 512K), 8013 (1M opt-in), 8188 (ComfyUI, not an LLM) |
| **agent** | Miyori's own daemon, `agent/app.py` — the loop with tools and MCP, exposed as the model id `miyori-agent` | rig | 9444 |
| hub | model board, bench history, test panel | rig | 9443 |
| gateway | the only public entry; routes `/hub`, `/agent`, `/` | rig | 8775 |
| trace proxy | optional speed footer / tap | rig | 9090 |
| **LibreChat** | the only UI (ADR-0005) | rig, container from `config/librechat/` | 8080 |
| bench | editor, `pytest`, `compileall`, `docker compose config`, `report_c.py` | the Windows box | — |

So the Windows box needs Python, git and Docker-for-validating-compose — not an engine
and not an agent. A bench run that needs a model points `targets.json` at the rig
(`http://192.168.88.202:8003/v1`) instead of `127.0.0.1`.

**Nothing from this project is hosted on Windows.** The bench runs the stack only to
test the UI against the rig; a container or an agent started there is a test instance and
dies with the session. The deployment is the rig: engine, agent, gateway, hub, LibreChat,
each a unit or a container with a restart policy. ADR-0006 says the agent is always up —
which is only true if it is a service, not a terminal.

The old `hardpro-*` deployment that used to sit on the rig is retired; its snapshot is in
`archive/04-SERVER-FACTS-2026-12-10.md`, and nothing in the live tree depends on it.


