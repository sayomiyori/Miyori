# Current state

Miyori is a self-hosted agent workspace with a Next.js Studio PWA, a FastAPI agent,
a gateway and an optional hub. See [ARCHITECTURE.md](ARCHITECTURE.md) for the service
contracts and [PROJECT-MAP.md](PROJECT-MAP.md) for the repository layout.

| Area | Available capabilities |
|---|---|
| Agent runtime | Streaming turns, tool calls and approvals, durable workflows, cancellation and reconnection |
| Models | Local and API profiles, per-model telemetry, context capacity checks and configurable GPU assignment |
| Studio | Image and video generation and preview, output gallery, 2× and 4× upscale, StudioFlow batch processing |
| Context | A 512K default working target, explicit capacity checks, compaction, FTS5 with optional vector retrieval and temporal memory |
| Tools and access | stdio and Streamable HTTP MCP, validated widgets, individual sessions, owner-scoped files and device pairing |
| Observability | GPU and model metrics, optional traces and benchmark reports |

[DEVELOPMENT.md](DEVELOPMENT.md) describes the verification commands. Benchmark
results and their test conditions are in [benchmarks/0.2/](benchmarks/0.2/).

## Deployment checks

Verify login, a streamed chat turn, cancellation and reconnection, media download
and the GPU inventory in the deployment being tested. Availability of local models,
media engines and external connectors depends on the configured profiles.
