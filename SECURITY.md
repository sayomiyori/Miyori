# SECURITY.md

## The design in one sentence

Miyori gives a language model a shell on your machine. Everything else follows from
that: the threat model is "the model, or whoever controls the model's input, can run
commands as the service user".

## Threat model

| Asset | Threat | Mitigation in 0.1.0 | Gap |
|---|---|---|---|
| Host filesystem | prompt injection asks the agent to read/write anywhere | workspace-relative paths by default, Basic auth | absolute paths are allowed; no allowlist |
| Shell | arbitrary command execution | auth required, timeout per call | no command allowlist, no approval prompt |
| MCP servers | a malicious server exfiltrates data | process isolation, stdio only | no sandbox, no per-tool permission |
| Web content | fetched page injects instructions | tool returns text only | no prompt-injection filtering |
| Model endpoints | key theft from config | `token_env` indirection | env file permissions are the operator's job |
| Sessions | local disclosure of prompts | SQLite on disk, service user | no encryption at rest |

## Deployment rules

1. **Never expose the gateway to the internet** without TLS and an auth layer in
   front of it. Basic auth over plain HTTP is a password in every request log.
2. Assign a dedicated Unix user. It should not be in `docker`, `sudo` or any
   privileged group.
3. `config/miyori.env` at mode `600`, owned by that user.
4. Bind services to `127.0.0.1` unless you have a network policy that says otherwise.
5. Put the model ports and the MCP servers on the same trust boundary as the agent —
   they are not a security boundary.
6. Log tool calls somewhere durable if more than one person can reach the agent.

## Services without authentication

Two helper processes deliberately have no credentials of their own and must stay on
loopback:

- `traceproxy/` — a transparent proxy that appends a speed footer. It relays whatever
  `Authorization` header the client sends, so it is not an authentication boundary and
  it must never be published. `run.sh` binds `127.0.0.1`; anything else is a deployment
  mistake.
- `experiments/02-three-way/tap.py` — the measuring tap. It refuses a non-loopback bind
  unless `--allow-public` is passed explicitly.

A local web page can still make a browser send requests to a loopback port. That is
inherent to every local service without CSRF or a token; the mitigation is binding to
loopback and not leaving such helpers running outside a measurement session.

## Known weaknesses (deliberate, tracked)

- No per-tool permissions yet (ROADMAP Phase 3).
- No approval step for dangerous commands.
- No rate limiting: one authenticated client can occupy the box.
- `shell` runs with the full rights of the service user.

## Reporting

Private channel only: open a GitHub security advisory on the repository, or email the
maintainer listed in the repository profile. Do not file a public issue with a
reproduction. Expect an acknowledgement within a few days.
