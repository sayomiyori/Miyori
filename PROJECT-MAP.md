# PROJECT-MAP.md

```
miyori/
├── README.md                  what it is, quick start
├── AGENTS.md                  rules for coding agents working in this repo
├── ARCHITECTURE.md            layers, contracts, context policy
├── CURRENT-STATE.md           what works, what does not, what is unverified
├── ROADMAP.md                 phases and exit criteria
├── PROJECT-MAP.md             this file
├── DEVELOPMENT.md             setup, tests, conventions
├── DECISIONS.md               ADR index
├── TASK-QUEUE.md              backlog, one bounded task at a time
├── CONTRIBUTING.md            how to send a change
├── SECURITY.md                threat model and reporting
├── pyproject.toml             package metadata, pytest config
├── agent/
│   ├── app.py                 FastAPI: sessions, SSE chat, OpenAI-compatible endpoint
│   ├── core.py                model loop, context budget, MCP bootstrap
│   ├── tools.py               tool belt + JSON schemas
│   ├── mcp.py                 stdio JSON-RPC MCP client
│   ├── skills.py              SKILL.md index
│   ├── store.py               SQLite sessions and messages
│   ├── status_report.py       read-only host report as a chat model
│   └── ui.html                bundled chat UI
├── gateway/
│   └── gateway.py             single entry, prefix routing
├── models/
│   ├── registry.py            catalog, GPU pinning, launch/stop, context policy
│   ├── api.py                 /api/models/* router
│   └── profiles.json          example catalog - replace paths and ports
├── hub/
│   ├── app.py                 board: profiles, GPU, bench, test panel
│   ├── model_tests.py         model checks with validators
│   └── style.css              board styling
├── traceproxy/
│   ├── trace_proxy.py         one upstream, speed footer
│   ├── aggregator.py          many upstreams, routes by model name
│   └── run.sh                 start a proxy for a known port
├── bin/
│   ├── miyori-model.py        CLI over the registry
│   └── sync-mcp.sh            build agent/mcp.json from workspace/mcp/servers.json
├── examples/
│   ├── miyori.env.example     every environment variable, documented
│   ├── mcp.example.json       filesystem, memory, git MCP servers
│   └── systemd/               agent, hub, gateway units
├── tests/                     pytest suite (52 tests, no network, no GPU, no live model)
├── experiments/02-three-way/  latency harness: raw model / agent / LibreChat-through-tap
├── benchmarks/0.2/            dated results: A+B summary, raw JSON, MCP transport table
├── config/                    agent rig: LibreChat, LiteLLM, MCP fleet, daemon env, catalog
├── bench/                     UI latency bench: targets, prompts, scorecard
├── docs/
│   ├── 00-STACK.md            rig: why LibreChat + LiteLLM + MCP fleet
│   ├── 01-WIRING.md           rig: ports, request paths, tool latency budget
│   ├── 02-ORCHESTRATION.md    rig: topology A vs B, who owns the loop
│   ├── 03-BEFORE-PUSH.md      rig: what blocks the commit, and every value it needs
│   ├── 04-SERVER-FACTS.md     rig: host facts the sizing is based on
│   ├── 05-THINKING.md         rig: reasoning-model handling
│   ├── 06-ONEC-RELAY.md       rig: 1C relay over the tunnel
│   ├── 07-RIG.md              rig: read order and which file wins on conflict
│   └── decisions/             ADR-0001..0004 + template
├── *.ps1                      Windows helpers: bios power, 1C tunnel install
└── .gitignore                 state, secrets, weights, workspace
```

## Runtime layout on a host

```
~/miyori/                     repo checkout
  config/miyori.env           environment (not in git)
  agent/mcp.json              MCP servers (generated or hand-written)
  agent/sessions.sqlite       session store
  hub/bench.sqlite            benchmark history
  models/profiles.json        catalog
  models/state.json           running processes
  logs/model-*.log            engine logs
  workspace/                  agent working directory: projects, skills, AGENTS.md
```

## Ports used by default

| Port | Service |
|---|---|
| 8775 | gateway |
| 9443 | hub |
| 9444 | agent |
| 8080 | chat frontend (external, gateway points here) |
| 8081 | example model backend |
| 9081 / 9083 / 9090 | trace proxies (optional) |
| 8003 | example local engine port from `profiles.json` |
