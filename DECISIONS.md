# DECISIONS.md — architecture decision record index

| ADR | Decision | Status |
|---|---|---|
| [0001](docs/decisions/ADR-0001-flat-packages.md) | Flat top-level packages, run from the repository root | accepted |
| [0002](docs/decisions/ADR-0002-context-512k.md) | Platform context default is 512K; profiles may declare a larger ceiling | accepted |
| [0003](docs/decisions/ADR-0003-no-proxy-on-direct-path.md) | No additional process on the direct path; trace proxy is opt-in | accepted |
| [0004](docs/decisions/ADR-0004-stdio-mcp-first.md) | MCP over stdio first; HTTP transport explicitly rejected for now | accepted |

## Adding a decision

1. Copy `docs/decisions/TEMPLATE.md`.
2. Number it `ADR-000N-short-name.md` (ASCII, kebab-case).
3. Write context (with evidence), decision, alternatives, consequences — including
   what becomes harder.
4. Add the row above. Superseding an ADR means editing its status, not deleting it.
