# Before publishing or deploying

1. Review the diff for credentials, database snapshots, private host details and
   data from a deployment.
2. Run the Python suite and compile check from [DEVELOPMENT.md](../DEVELOPMENT.md).
3. Type-check and build Studio using the checked-in dependency lockfile.
4. For a deployment, prepare the rollback and verify login, streaming, media
   download and runtime telemetry through the configured entry point.

Use example settings from [config/](../config/) and [examples/systemd/](../examples/systemd/).
Keep authentication settings and operator-specific endpoints in the runtime environment.
