# Optional relay for a remote data connector

A connector on a separate network can reach its upstream through a restricted
relay. Configure the connector with your own host names and credentials in the
runtime environment.

- Grant narrowly scoped read access to the upstream data.
- Bind forwarding endpoints and the connector locally where possible.
- Verify TLS on the upstream connection and use separate identities for each direction.
- Check transport connectivity and the connector health endpoint before issuing a
  small, read-only request.

Use [SECURITY.md](../SECURITY.md) for network and credential handling.
