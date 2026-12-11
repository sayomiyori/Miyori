# MCP transport comparison (T-1.6, 2026-12-10)

Same hand-rolled MCP server, same tools, same payloads. stdio measured with the
repository client (`agent/mcp.py`); HTTP with a minimal JSON-RPC client over httpx —
the repo has no HTTP client yet, so that number is an optimistic lower bound.

| Metric | stdio | HTTP |
|---|---:|---:|
| cold init (spawn + initialize + tools/list) | 41.7 ms | 4.2 ms (server already up) |
| server boot | — | 72.8 ms |
| first call | 0.3 ms | 0.6 ms |
| warm call median (20 calls) | **0.044 ms** | **0.462 ms** |
| warm call p95 | 0.069 ms | 0.569 ms |
| 16 KB payload | 0.221 ms | 0.591 ms |
| fresh connection per call | — | 1.4 ms |
| server RSS | 19.6 MiB | 20.2 MiB |
| cleanup after client exit | process gone | process gone |
| call after shutdown | 0.0 ms, `McpError` | 0.3 ms, `ConnectError` |

## Reading

stdio is about ten times cheaper per call, but both are sub-millisecond and irrelevant
next to a 1.7–2.1 s model call. HTTP pays one 73 ms boot per service and 1.4 ms per fresh
connection, so any HTTP client must reuse connections. Memory is dominated by the server
process, not the transport. Both fail fast and clean up.

## The trap

A naive HTTP server without `TCP_NODELAY` measured **42 ms per call** on loopback — a
Nagle / delayed-ACK artifact, not a transport property. Comparing transports without
fixing that produces a 100x wrong conclusion. Any HTTP MCP server must set it.

## What this does and does not decide

Latency does not decide the transport. The decision rests on operational grounds:
remote servers, authentication, process lifetime, and who owns the health check. ADR-0004
(stdio first) stays in force until that decision is written.

Raw data: `mcp-transport-results.json`. Harness: `experiments/02-three-way/` is for the
0.2 latency work; this comparison is a separate script, kept with the run.
