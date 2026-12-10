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
