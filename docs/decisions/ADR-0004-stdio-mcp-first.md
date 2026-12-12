# ADR-0004 — MCP over stdio first

- Date: 2026-12-10
- Status: **superseded by ADR-0009** (streamable-http client landed in `agent/mcp.py`)

## Context

MCP servers come in two transports: a child process speaking JSON-RPC over stdio, and
an HTTP/SSE endpoint. The agent runs on the same host as its tools, so a child process
is reachable without networking, without a port to secure, and without a second auth
story.

An HTTP transport would need: server discovery, per-server tokens, TLS or a private
network, health checks and a retry policy — before the first tool call works.

## Decision

1. Ship the stdio client only (`agent/mcp.py`, protocol `2025-06-18`).
2. `url` in a server spec is accepted by the loader but raises a clear error at start
   ("http MCP transport is not implemented: use stdio") instead of failing silently.
3. An HTTP transport is added when a real server requires it — with an ADR that says
   how its credentials and health are handled.

## Alternatives

- Implement both transports now: doubles the surface before any server needs it.
- Use a third-party MCP client library: an extra dependency for ~160 lines of
  JSON-RPC, and a second set of bugs to debug when a server misbehaves.

## Consequences

- Tools are isolated by process; a crashing server does not take the agent down.
- A remote MCP server must be bridged locally (ssh, a local proxy) until HTTP lands.
- Server lifecycle is the agent's job: start once, reuse, terminate on exit.
