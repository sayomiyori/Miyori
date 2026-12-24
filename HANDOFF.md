# Contributor handoff

Start with [ARCHITECTURE.md](ARCHITECTURE.md) and [CURRENT-STATE.md](CURRENT-STATE.md).
Use [TASK-QUEUE.md](TASK-QUEUE.md) to find pending checks and [DEVELOPMENT.md](DEVELOPMENT.md)
to set up a local checkout.

## Verification

- Run the Python suite and compile check.
- Type-check and build Studio from the tracked lockfile.
- For a server release, verify authenticated health, streaming, download and GPU
  inventory using the runtime's configured services.

Record the revision, environment and results with each change. Keep host settings
in the environment and use the examples in the repository as deployment templates.
