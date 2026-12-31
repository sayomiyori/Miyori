# Miyori Studio Threat Model

Last reviewed: 2026-12-31 (post Roadmap v4 hardening).

## 1. Architecture and Trust Boundaries

Miyori runs as a self-hosted single-host AI workspace behind a TLS/loopback reverse proxy:

1. **External / LAN Client Boundary (`gateway/gateway.py` on `:8775`, behind TLS `:8443`):**
   - Terminates client sessions, enforces HTTP framing caps, connection/idle limits, security headers (`X-Frame-Options`, `Content-Security-Policy`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`), `AuthRateLimiter`, and `Secure`/`HttpOnly`/`SameSite` cookies.
   - Proxies requests to local services on `127.0.0.1` only: Miyori Studio PWA (`web/` on `:8080`), Agent API (`agent/app.py` on `:9444`), and Model Hub (`hub/app.py` on `:9443`).
2. **Application and Session Boundary (`agent/`, `hub/`, `web/`):**
   - Separates `admin` and `member` accounts with per-user SQLite ownership checks (`sessions`, `messages`, `memories`, `projects`, `turns`, `device_pairings`) and per-user workspace/media sandboxes.
   - Enforces the 524K context policy (ADR-0002): requests that exceed the active model window are rejected explicitly rather than silently truncated.
3. **Loopback Engine and Tool Sidecar Boundary (`models/`, `config/mcp/`, `traceproxy/`, `bin/`):**
   - Local LLM engines (`seppia` / `vllm` / `llama-server` on GPU 0 `:8003`), Media Router (`:8180` on GPU 2), BiRefNet BG (`:8189`), StudioFlow-2K (`:8190`), `qwen3-tts` (`:8191`), Retrieval (`:9110`), Traceproxy (`:9090`), and Dockerized Streamable-HTTP MCP sidecars (`:9100-9106`) bind strictly to `127.0.0.1` (never `0.0.0.0` on host network).
   - GPU 1 is hardware-excluded by policy (ADR-0009) across `models/registry.py`, `profiles.json`, Hub UI, and GPU workers.

## 2. Protected Assets

- **Credentials and secrets:** `config/miyori.env` (mode `0600`), external API provider keys in `providers.json` (mode `0600`), SQLite auth/session database (`0600`), `MIYORI_MCP_TOKEN`, `MIYORI_TA_AUTH_TOKEN`, `MIYORI_RETRIEVAL_TOKEN`, SSH keys under `/keys`.
- **User data isolation:** `member` sessions, attachments, memories, and workspace files must never cross user boundaries or read host paths outside the user's sandbox.
- **Host compute integrity:** GPU 1 exclusion (ADR-0009), bounded memory/PID/timeout budgets, and prevention of arbitrary command execution via model launch flags or tool injection.
- **Supply chain integrity:** reproducible builds with pinned npm versions, digest-pinned Docker images (`@sha256`), hash-pinned Python sidecar dependencies, and pinned Hugging Face model revisions (`40-char SHA` + `local_files_only`).

## 3. Threat Categories and Mitigations

### 3.1 Authentication, RBAC and Session Isolation
- PBKDF2 password hashing with minimum length enforcement, session revocation on password rotation, and bounded loopback `AuthRateLimiter`.
- `member` role is confined to its workspace sandbox (`safe_workspace_file` and relative attachment validation), denied host `shell`/`ssh` tools, and restricted to an explicit MCP server allowlist (`MIYORI_MEMBER_MCP_SERVERS`, default `docs`, `media`, `comfy`).
- Bearer `/v1/chat/completions` sessions enforce owner isolation; deleting a user drains active turns and purges `device_pairings`, sessions, projects, and memories.

### 3.2 Prompt Injection, MCP Tool Poisoning and Rug Pulls
- MCP tool schemas are fingerprinted via SHA-256 digests to detect Rug Pull mutations and sanitized before injection into system prompts.
- External MCP outputs (`docs`, `media`, `eis`) and fetched web content are wrapped in explicit untrusted delimiters.
- Interactive `permission_mode="ask"` classifies write/network/shell tools (including `http_fetch`) as approval-required with secret-redacted previews and fail-closed timeouts.
- Preview endpoints signed with `ptok` enforce strict sandboxed CSP (`frame-ancestors 'self'`, no external `https:` egress) and `Cache-Control: no-store`.

### 3.3 Sidecar, Registry and Worker Privilege Escalation
- `mcp-shell` resolves paths strictly inside `WORKSPACE` and `DOCS_ROOTS`, blocks `/`, `/keys`, `/proc` and glued short flags (such as `-f/keys/...`), and scrubs PID 1 environment variables.
- `models/registry.py` enforces a per-backend allowlist of safe HTTP launch `args` (blocking vLLM/llama.cpp `argparse` prefix abbreviations and arbitrary plugin/host flags) and cross-process locking (`switch.lock`).
- MCP sidecars, `traceproxy/aggregator.py` (`/v1/` passthrough only), Retrieval (`:9110`), and loopback GPU workers enforce fail-closed token authentication by default (requiring explicit dev opt-in to disable).

### 3.4 SSRF, Resource Exhaustion and DoS
- Outbound HTTP (`http_fetch`, provider probes, media downloads) enforces DNS-pinned SSRF checks rejecting private, link-local, metadata, and loopback targets (unless explicitly local provider), bounded byte/char caps (`max_chars` up to 100K, `max_bytes` up to 1 MiB), `Accept-Encoding: identity` / raw streaming caps against gzip bombs, and stdlib `html.parser.HTMLParser` instead of quadratic regexes.
- Document ingestion and workers bound PDF pages, OCR/pixmap sizes, ZIP total uncompressed bytes, ComfyUI steps/batch/resolution, workflow step counts, chunked request body sizes, and concurrent GPU inference via semaphores.

### 3.5 Supply Chain
- `web/package.json` pins exact semver ranges (zero `"latest"`) with `postcss` security override `>= 8.5.23`.
- All Dockerfiles and `docker-compose.yml` files under `config/` pin images by immutable `@sha256` digests; the 6 Miyori Python MCP sidecars run non-root with `cap_drop: [ALL]`, `no-new-privileges`, `mem_limit`, `pids_limit`, and `healthcheck`, while `mcp-browser` uses the digest-pinned `h4ckf0r0day/obscura` headless Rust image with read-only rootfs, capability, and resource limits.
- `config/mcp/servers.json` avoids host runtime `npx -y` package downloads.
- Secret redaction covers case-insensitive env/token patterns across logs, approvals, and `.gitguardian.yaml` tracks repository scanning hygiene.

## 4. Residual Risks and Operator Requirements

- **Single-host loopback trust model:** services on `127.0.0.1` assume the host OS account running Miyori is trusted; host-network containers (`mcp-comfy`, `mcp-media`, `mcp-onec`, `mcp-eis`) share loopback and therefore MUST run with `MIYORI_MCP_TOKEN`, `MIYORI_TA_AUTH_TOKEN`, and `MIYORI_RETRIEVAL_TOKEN` configured in `config/miyori.env`.
- **Admin authority:** users with role `admin` can run host `shell` commands, configure external API providers, and switch local GPU models by design.
- **Secret rotation:** any credential accidentally written to a tracked file or shell history must be treated as compromised and rotated immediately.
- **Optional third-party services:** Grafana, Langfuse, LibreChat, and Temporal stacks have telemetry disabled in tracked compose files, but operators must maintain strong secrets in each stack's local `.env`.
