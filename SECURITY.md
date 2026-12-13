# SECURITY.md

## The design in one sentence

Miyori gives a language model a shell on your machine. Everything else follows from
that: the threat model is "the model, or whoever controls the model's input, can run
commands as the service user".

## Threat model

| Asset | Threat | Mitigation in 0.1.0 | Gap |
|---|---|---|---|
| Host filesystem | prompt injection asks the agent to read/write anywhere | workspace-relative paths by default, per-user PBKDF2 `HttpOnly` cookie / Basic auth, member sandbox & per-user `users/<owner>/media/` isolation, `safe_read`/`ask` permission modes & `disabled_tools` | absolute paths are allowed for admins in `auto` mode; no allowlist when admin sets `auto` |
| Shell | arbitrary command execution | auth + brute-force `AuthRateLimiter`, `no_shell`/`safe_read`/`ask` interactive per-call approvals (`T-3.1`), `shell=False` MCP argv gate (`shell_srv.py`), timeout per call | `shell` runs with service-user rights once approved or in `auto` mode |
| MCP servers | a malicious server exfiltrates data | `stdio` process isolation + `127.0.0.1` loopback-bound Docker Compose sidecars (`Streamable-HTTP`), workflow/OData/HTML guards, transport circuit breaker (`T-3.2`) | no runtime container sandbox/ToolHive yet (`Phase 3`) |
| Web content | fetched page injects instructions | `http_fetch` SSRF DNS/IP pinning + redirect re-checks (`agent/security.py`), tool returns text only | no prompt-injection filtering |
| Model endpoints | key theft from config | `token_env` / `api_key_env` indirection, git-ignored `providers.json` (mode `600`, masked in API) | env/provider file permissions are the operator's job |
| Sessions & multi-user state | local or cross-user disclosure | SQLite WAL on disk, strict `owner` isolation across sessions/projects/memories/FTS5 | no encryption at rest |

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

- Interactive per-call approval prompts (`permission_mode="ask"`, `T-3.1`) and sliding-window auth brute-force rate limiting (`AuthRateLimiter`, `429` + `Retry-After`) are shipped; authenticated client compute quotas (per-turn token caps) remain operator-configured.
- No runtime MCP container sandbox beyond loopback Docker Compose yet (ToolHive / Phase 3).
- `shell` runs with the full rights of the service user when `permission_mode=auto` or once explicitly approved by an admin.

## Reporting

Private channel only: open a GitHub security advisory on the repository, or email the
maintainer listed in the repository profile. Do not file a public issue with a
reproduction. Expect an acknowledgement within a few days.
