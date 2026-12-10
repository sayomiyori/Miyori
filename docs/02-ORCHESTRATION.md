# 02 — ORCHESTRATION: who owns the loop

Two answers exist, and they are not interchangeable. Pick one per session, not both.

## The layer split

| Layer | Owner in topology A | Owner in topology B |
|---|---|---|
| Chat UI, sessions, mobile PWA, artifacts | LibreChat | LibreChat |
| Agent loop, tool policy, approvals | LibreChat `agents` endpoint | **OpenClaw Gateway** |
| MCP client + registry | `librechat.yaml:mcpServers` | `openclaw.json5:mcp.servers` |
| Subagents | LibreChat `subagents` capability | OpenClaw subagents / cross-agent |
| Model switchboard | Miyori gateway | Miyori gateway |
| Channels (Telegram, WhatsApp, ...) | none | OpenClaw |

Both topologies keep Miyori as the model switchboard. Neither one puts a proxy on the
local direct path.

## Topology A — LibreChat owns everything (default)

```
browser -> LibreChat(:8080) -> Miyori gateway(:8775) -> model
                 |
                 +-> MCP sidecars (:9101..:9105, stdio playwright/filesystem)
```

Config: `config/librechat/librechat.yaml`. One process that serves both UI and loop. Fewest
moving parts, fewest hops, and the tool policy you can read in one file.

Use it when: the work is a workspace (documents, artifacts, files, 1C, generation in chat),
and you do not need a phone-native or channel entry.

## Topology B — LibreChat is the UI, OpenClaw owns the loop

```
browser -> LibreChat(:8080) -> OpenClaw Gateway(:18789)/v1 -> agent run
                                      |-> MCP sidecars (same fleet)
                                      +-> Miyori gateway(:8775) -> model
```

Config: `config/librechat/librechat.openclaw.yaml` + `config/openclaw/gateway.json5`.

This is supported by OpenClaw, not a hack: the Gateway serves `/v1/chat/completions`,
`/v1/models`, `/v1/embeddings` when `gateway.http.endpoints.chatCompletions.enabled` is on,
and — the line that matters — *"Requests run as a normal Gateway agent run (same codepath
as `openclaw agent`), so routing, permissions, and config match your Gateway."*

Use it when: you want the loop's policy model (sandbox vs tool policy vs elevated), the MCP
registry with OAuth, model failover, cron/standing orders, and channels, while keeping a UI
that actually renders documents.

### What you give up in B

- LibreChat's `deferred_tools`, `toolApproval`, and `subagents` capabilities go unused —
  the loop is elsewhere. Their equivalents are `tools.profile` / `tools.allow` / `tools.deny`
  in OpenClaw.
- One more process on the box, and one more hop on loopback before the model call.
- Two config files to keep in sync with `config/mcp/servers.json`.

### What you gain in B

- `tools.deny` is enforced by the loop, not by the UI. A tool the loop does not have cannot
  be called by a prompt injection, a clever model, or a phone client.
- Sandbox vs tool policy vs elevated is a three-tier model; LibreChat's deny/ask is two.
- The same agent is reachable from Telegram/WhatsApp with zero extra work, which is the
  cheap answer to "удобно на телефоне".
- `agents.defaults.utilityModel` keeps titles/summaries off the big local card by design.

## Do not run both loops

Stacking LibreChat agents on top of an OpenClaw agent endpoint gives you two tool policies,
two approval prompts, and two histories for one turn. It fails quiet: no error, just a
slower reply and a bigger context bill. One session, one owner.

## Latency, stated plainly

| Path | Hops to the model |
|---|---|
| LibreChat → Miyori gateway → backend | 2 |
| LibreChat → OpenClaw → Miyori gateway → backend | 3, all loopback |

Decode speed is unaffected by either. What changes is per-turn prefill: OpenClaw assembles
its own system prompt, agent directives, and tool surface. On a 512K-context rig that is
where the difference shows, and it is measurable: run the same prompt through both and
compare TTFT in the hub board. Do not guess.

## Security note for topology B

OpenClaw documents its OpenAI-compatible endpoint as **full operator access**: a valid
Gateway token is an owner credential, and the endpoint can use any tool the target agent's
policy allows. Keep it on loopback or a private tailnet. It must never be the public face —
Miyori's gateway stays the only public entry, and LibreChat is what the phone reaches.

## Filling the env

| Variable | Where | Meaning |
|---|---|---|
| `OPENCLAW_GATEWAY_TOKEN` | LibreChat `.env` and OpenClaw | shared secret; LibreChat sends it as the endpoint apiKey |
| `OPENCLAW_BASE` | LibreChat `.env` | `http://host.docker.internal:18789/v1` if OpenClaw runs on the host |
| `MIYORI_PASS` | OpenClaw env | provider key for the local card |
| `LITELLM_KEY` | OpenClaw env | provider key for the review lane |

OpenClaw defaults to port 18789. Confirm with `openclaw gateway status` before pointing
LibreChat at it, and hit `/v1/models` with the token once — if it lists `openclaw/default`,
the UI will connect.
