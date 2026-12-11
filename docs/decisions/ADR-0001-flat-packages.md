# ADR-0001 — Flat top-level packages

- Date: 2026-12-10
- Status: accepted

## Context

The agent, the model switchboard and the hub share modules (`models.registry` is
imported by both the agent and the CLI; `hub.model_tests` is called by the board and
by `miyori-model test`). The services are started as
`python -m uvicorn agent.app:app` from the repository root, and the systemd units
use a working directory, not an installed package.

A `src/miyori/...` layout would require either installing the package into every
service environment or teaching every unit a `PYTHONPATH`. Both add a failure mode
that is invisible until a machine is rebuilt.

## Decision

Keep five flat top-level packages: `agent`, `gateway`, `models`, `hub`, `traceproxy`.
Imports are absolute from the repository root. `pyproject.toml` lists them for
packaging, but running from a checkout is the supported deployment.

## Alternatives

- `src/` layout with an editable install: cleaner namespace, but the deployment would
  depend on `pip install -e .` in each environment and on the venv surviving upgrades.
- One package with submodules: simpler imports, but a gateway failure would require
  shipping the agent with it, and a single-file service could no longer be deployed
  alone.

## Consequences

- A checkout is runnable; there is no build step between editing and running.
- Names like `models` and `hub` are generic and could collide with a future dependency
  that is imported at the same level. The mitigation is a pinned dependency list, not
  a rename.
- Cross-package imports stay explicit, so the dependency direction is readable in the
  import lines.
