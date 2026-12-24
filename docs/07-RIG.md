# Model and media hosts

Miyori can share a host with inference and media workers or connect to separately
managed backends. Set model addresses and GPU assignments in the model catalog.
Use [ARCHITECTURE.md](../ARCHITECTURE.md) and the [systemd examples](../examples/systemd/)
to map the gateway, web UI, agent, hub and workers to your installation.

Before starting a GPU-backed service, compare its memory requirement with the
available VRAM and check which profiles share the card. The three-card reference
layout in [ADR-0009](decisions/ADR-0009-streamable-http-mcp-and-single-gpu-vision.md)
assigns dedicated cards to chat inference and media processing and reserves the
remaining card for an independently managed workload.

Check each backend's health, the model catalog and telemetry after changing
device allocation. See [01-WIRING.md](01-WIRING.md) for StudioFlow configuration.
