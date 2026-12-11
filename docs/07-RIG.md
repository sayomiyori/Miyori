# Miyori — agent rig (front-end + orchestration + tools)

This tree is the deliverable configuration for the Miyori workspace: a ready front-end,
a model/tool orchestrator, and the MCP tool fleet the agent needs. Nothing here replaces
Miyori's own five processes; it plugs into them.

Read order:

| File | What it decides |
|---|---|
| `docs/00-STACK.md` | why LibreChat + LiteLLM + MCP fleet, with the evidence |
| `docs/01-WIRING.md` | ports, request paths, tool-latency budget |
| `docs/02-ORCHESTRATION.md` | who owns the agent loop: topology A vs B |
| `docs/03-BEFORE-PUSH.md` | what blocks the commit, and every value it needs |
| `docs/04-SERVER-FACTS.md` | host facts the rig is sized against |
| `docs/05-THINKING.md` | reasoning-model handling |
| `docs/06-ONEC-RELAY.md` | 1C relay over the tunnel |
| `config/librechat/librechat.yaml` | endpoints, agents, model specs, MCP servers |
| `config/librechat/librechat.openclaw.yaml` | UI-only variant: the loop lives in OpenClaw |
| `config/openclaw/gateway.json5` | orchestrator: providers, MCP registry, tool policy |
| `config/librechat/docker-compose.yml` | the whole stack in one file |
| `config/librechat/.env.example` | every secret, named and blank |
| `config/litellm/litellm.yaml` | API-model routing, fallbacks, cooldowns |
| `config/miyori/profiles.json` | GPU->model catalog defaults (512K policy) |
| `config/miyori/miyori.env.example` | daemon environment |
| `config/mcp/servers.json` | single source of truth for MCP servers |
| `config/mcp/` | four self-hosted MCP servers + Dockerfile |
| `config/librechat/docker-compose.lab.yml` | both topologies at once: A on 8090, B on 8091 |
| `bench/` | latency script, task list, scorecard, decision rule |

Quick start (Linux server, Docker + compose v2):

```bash
cp config/librechat/.env.example config/librechat/.env
cp config/mcp/.env.example     config/mcp/.env
cp config/miyori/miyori.env.example config/miyori/miyori.env
# fill secrets in all three, chmod 600, then
cd config/librechat && docker compose up -d --build
```

The agent UI lands on `http://<host>:8080`; Miyori's gateway keeps `:8775` as the only
public entry and proxies `/` there, so the existing deployment shape does not change.

## Relationship to the core tree

The rig is an overlay, not a fork. `agent/`, `models/`, `hub/`, `gateway/` and
`traceproxy/` stay authoritative for the loop, the switchboard, the panels and the
routing; `config/` and `bench/` add the front-end, the API router and the MCP fleet
around them. Where both trees name the same thing:

- `config/miyori/profiles.json` mirrors `models/profiles.json`; the core file wins on
  conflict, the rig file carries the deployment defaults (GPU -> model mapping, 512K
  context policy).
- `config/miyori/miyori.env.example` mirrors `examples/miyori.env.example`; the core
  file is the reference, the rig file adds the container-facing values.
- `config/mcp/servers.json` is the single source for MCP server definitions on the rig
  side; `agent/mcp.json` remains the agent's own runtime config (untracked, generated
  by `bin/sync-mcp.sh`).
- `bench/` and `experiments/02-three-way/` are two harnesses for the same question; the
  core experiment measures the three-way loop, the rig bench measures UI latency.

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
| **engine** | `llama-server` (llama.cpp) or vLLM: the thing that loads weights and answers `/v1/chat/completions` | rig, one per GPU, started by `bin/miyori-model.py` or systemd | 8003 (35B-A3B), 8013 (1M profile), 8188 (ComfyUI, not an LLM) |
| **agent** | Miyori's own daemon, `agent/app.py` — the loop with tools and MCP, exposed as the model id `miyori-agent` | rig, systemd `hardpro-agent` | 9444 |
| hub | model board, bench history, test panel | rig, `hardpro-hub` | 9443 |
| gateway | the only public entry; routes `/hub`, `/agent`, `/` | rig, `hardpro-gateway` | 8775 |
| trace proxy | optional speed footer / tap | rig, `hardpro-trace` | 9090 |
| **LibreChat** | the UI under test in scenario C | rig, container from `config/librechat/` | 8080 (free on the rig) |
| bench | editor, `pytest`, `compileall`, `docker compose config`, `report_c.py` | Windows `HOME-PC` | — |

So the Windows box needs Python, git and Docker-for-validating-compose — not an engine
and not an agent. A bench run that needs a model points `targets.json` at the rig
(`http://192.168.88.202:8003/v1`) instead of `127.0.0.1`.

The one thing the rig does **not** have yet is LibreChat: it serves Open WebUI
(`hardpro-openwebui`) today. Scenario C is exactly the measurement that says whether
swapping that UI for LibreChat is worth it — LibreChat is the candidate, not the
incumbent.

