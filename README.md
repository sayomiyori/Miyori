# Miyori

**A self-hosted agent workspace for your own machines.** One small daemon that gives a
local language model a shell, files, the web, MCP servers and a GPU-aware model
switchboard — behind one password, with no cloud in the loop.

Miyori is built for people who run models on their own hardware: one or more GPUs,
one box, several engines. It does not try to be a chat product. It tries to be the
part you actually use every day — the loop that turns "the model said something" into
"the machine did something, and here is the proof".

```
+------------------+          +----------------------------------------------+
| browser / phone  |  Basic   |  gateway :8775                               |
| OpenAI client    +--------->|   /hub   -> model board      :9443           |
+------------------+          |   /agent -> agent daemon     :9444           |
                              |   /      -> chat frontend    :8080           |
                              +----------------------+-----------------------+
                                                     |
                        +----------------------------+----------------------------+
                        |                 |                    |                  |
                  agent loop        model switchboard     trace proxy      hub panels
                  (tools, MCP)      (profiles, GPUs)      (speed footer)   (bench, tests)
                        |                 |
                  llama.cpp / vLLM / any OpenAI-compatible backend
```

## What is in the box

| Piece | What it does |
|---|---|
| `agent/` | the loop: streaming model calls, tool execution, session store, MCP client, skills |
| `models/` | model switchboard: profiles, GPU pinning, roles, on-demand start/stop, context policy |
| `hub/` | model board: live profiles, VRAM, speed benchmark, model test panel with history |
| `gateway/` | one TCP entry that routes `/hub`, `/agent` and everything else by path prefix |
| `traceproxy/` | optional proxy that appends real numbers (tok/s, TTFT, tokens) to answers |
| `bin/` | `miyori-model` CLI and an MCP config generator |
| `examples/` | env file, MCP config, systemd units |

Tools the agent gets out of the box: `shell`, `read_file`, `write_file`, `edit_file`,
`list_dir`, `grep`, `http_fetch`, `web_search`, `model_list`, `gpu_status`,
`skill_list`, `skill_read`, plus every tool from your MCP servers as
`mcp__<server>__<tool>`.

## Context policy

The platform default is **512K tokens**. A model profile may declare a larger ceiling:

```jsonc
"context": { "default": 524288, "max": 1048576 }
```

Requests that cannot fit are rejected with `context_exceeds_model_limit` — never
silently truncated. 1M is an optional profile, not the platform default.

## Quick start

```bash
git clone https://github.com/sayomiyori/miyori.git
cd miyori
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]" -c constraints.txt

cp examples/miyori.env.example config/miyori.env
# set MIYORI_PASS, MIYORI_USER, engine paths
cp examples/mcp.example.json agent/mcp.json     # or: bin/sync-mcp.sh

python -m uvicorn agent.app:app --host 127.0.0.1 --port 9444
python -m uvicorn hub.app:app   --host 127.0.0.1 --port 9443
python gateway/gateway.py                      # 127.0.0.1:8775
```

Point `MIYORI_MODEL_BASE` at any OpenAI-compatible endpoint, or install a catalog
(`models/profiles.json`) and let the switchboard start engines for you:

```bash
./bin/miyori-model.py check        # ports, files, GPUs, context
./bin/miyori-model.py list         # online / running / stopped per profile
./bin/miyori-model.py start qwen4-local
```

For production use the units in `examples/systemd/`.

## Requirements

- Python 3.11+
- Linux for the full feature set (the agent's `shell` tool runs bash; systemd
  units assume Linux)
- optional: `nvidia-smi` for GPU panels, `llama-server` and/or `vllm` for starting
  models, Node for `npx`-based MCP servers

Windows and Linux are tested: the gateway, hub and model switchboard run on both,
and the registry's process handling has a Windows path with its own tests. The agent
loses its `shell` tool where bash is absent. macOS is POSIX-compatible but untested.

## Security model

The agent executes commands on the host by design. That means:

- never expose the gateway to the internet without TLS and a real auth layer;
- keep `MIYORI_PASS` long and random;
- give the service its own Unix user;
- read [SECURITY.md](SECURITY.md) before the first `systemctl enable`.

## Status

`0.1.0` - extracted from a working single-box deployment, cleaned up for public use.
The agent loop, model switchboard, hub and gateway are exercised in daily use; the
MCP client speaks JSON-RPC 2025-06-18 over stdio. Known gaps are tracked in
[TASK-QUEUE.md](TASK-QUEUE.md).

## Documentation

[ARCHITECTURE.md](ARCHITECTURE.md) · [ROADMAP.md](ROADMAP.md) · [CURRENT-STATE.md](CURRENT-STATE.md) ·
[PROJECT-MAP.md](PROJECT-MAP.md) · [DEVELOPMENT.md](DEVELOPMENT.md) · [DECISIONS.md](DECISIONS.md) ·
[CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md)

## License

[Apache License 2.0](LICENSE) — free for commercial and non-commercial use, modification,
redistribution and forks, with an explicit patent grant from contributors. You must keep
the license and copyright notices. Distributing a modified version does not require
publishing your source, including when you run it as a service.

Third-party runtime dependencies (FastAPI, uvicorn, httpx, pydantic) are permissively
licensed (MIT / BSD-3-Clause) and compatible with Apache-2.0; no third-party source is
vendored into this repository. See `NOTICE` for the required notices.


## Rig overlay

`config/`, `experiments/`, `docs/00-STACK.md`, `docs/05-THINKING.md`, `docs/06-ONEC-RELAY.md` and the
Windows helpers at the repo root are the agent rig: LibreChat front-end, LiteLLM
review lane and the self-hosted MCP fleet. They plug into the
five processes above without changing the deployment shape. Read
[docs/07-RIG.md](docs/07-RIG.md) for what decides what, and which file wins where
the two trees name the same thing.