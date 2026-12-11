# archive — retired material, kept as history

Nothing in this directory is wired into the running system. It is here because a
decision is only honest if the road not taken is still readable. Do not fix bugs here;
if something in `archive/` becomes relevant again, copy what is useful into the live
tree and say why in the commit.

Retired 2026-12-11 with ADR-0005 (LibreChat is the UI; the loop stays in Miyori) and
with the move to a new deployment on the chosen qwen4-35b engine configuration.

| File | What it was | Why it is retired |
|---|---|---|
| `02-ORCHESTRATION-A-vs-B.md` | who owns the agent loop: LibreChat `agents` (A) vs OpenClaw (B) | both topologies put the loop outside Miyori; ADR-0005 puts it in the agent |
| `librechat.openclaw.yaml` | LibreChat as a pure UI in front of OpenClaw | OpenClaw is not part of the new system |
| `openclaw-gateway.json5` | OpenClaw gateway config: providers, MCP registry, tool policy | same |
| `docker-compose.lab.yml` | both topologies side by side, A on 8090, B on 8091 | the comparison it existed for is over |
| `bench-A-vs-B/` | latency script, task list, scorecard, decision rule for A vs B | the decision is made; measurement now lives in `experiments/02-three-way/` |
| `04-SERVER-FACTS-2026-12-10.md` | snapshot of the old `hardpro-*` deployment read over SSH | the old deployment is retired; hardware facts that still matter are re-stated in `docs/07-RIG.md` |

Kept on purpose, still live: `docs/05-THINKING.md` (engine-side thinking-off behaviour on
qwen4-35b-a3b), `docs/06-ONEC-RELAY.md` (1C relay infrastructure, independent of the
agent), `docs/00-STACK.md` (the UI comparison, which is now the evidence behind
ADR-0005), `docs/01-WIRING.md`, `docs/03-BEFORE-PUSH.md`.
