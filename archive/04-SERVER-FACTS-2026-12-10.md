# Reference hardware notes (2026-12-10)

The early reference system used three RTX 3090 cards with 24 GiB per card.
The evaluation exercised single-card inference and assigned media generation to
a separate card. The topology informed [ADR-0009](../docs/decisions/ADR-0009-streamable-http-mcp-and-single-gpu-vision.md).

For a current installation, see the [host setup notes](../docs/07-RIG.md).
The [benchmark reports](../benchmarks/0.2/) contain the recorded measurements
and test settings.
