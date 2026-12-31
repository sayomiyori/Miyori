# Current state

Miyori is a self-hosted agent workspace with a Next.js Studio PWA, a FastAPI agent,
a gateway and an optional hub. See [ARCHITECTURE.md](ARCHITECTURE.md) for the service
contracts and [PROJECT-MAP.md](PROJECT-MAP.md) for the repository layout.

| Area | Available capabilities |
|---|---|
| Agent runtime | Streaming turns (`assistant_delta`/`reasoning_delta`), 20 built-in tools, approvals, durable SQLite/Temporal workflows, cancellation and reconnection |
| Models | Local (`seppia`, `vllm`, `llamacpp`, `command`) and external profiles, `systemd_unit` liveness, per-model telemetry, context capacity checks and ADR-0009 GPU policy |
| Studio | Image and video generation via GPU 2 Media Router (`:8180`), output gallery, 2× and 4× upscale, BiRefNet BG (`:8189`) and StudioFlow-2K (`:8190`) workers |
| Context | A 512K default working target, explicit capacity checks, pair-safe compaction, lossless 16 MiB FTS5 vault with optional vector retrieval and temporal memory |
| Tools and access | stdio and Bearer-authenticated Streamable HTTP MCP (`127.0.0.1:9100..9106`), validated widgets, strict owner isolation, sandboxed member workspaces and device pairing |
| Observability | GPU and model metrics, W3C `traceparent`, redacted turn logs, fail-closed Grafana (`:3001`), optional Jaeger/Langfuse traces and benchmark reports |

[DEVELOPMENT.md](DEVELOPMENT.md) describes the verification commands. Benchmark
results and their test conditions are in [benchmarks/0.2/](benchmarks/0.2/).

## Deployment checks

Verify login, a streamed chat turn, cancellation and reconnection, media download
and the GPU inventory in the deployment being tested. Availability of local models,
media engines and external connectors depends on the configured profiles.
