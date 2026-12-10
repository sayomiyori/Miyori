# ADR-0003 — No additional process on the direct path

- Date: 2026-12-10
- Status: accepted

## Context

An OpenAI-compatible proxy between a chat frontend and a model backend is the easiest
place to add tracing, caching or normalisation — and the easiest way to add latency,
a new failure mode and a second configuration surface. The gateway already exists as
the single entry point for routing; it is on the path by design.

## Decision

1. The direct path is `client -> gateway -> backend`. Nothing else.
2. `traceproxy` stays opt-in: it is a debugging and measurement tool, not a required
   hop. It is not started by any unit shipped here.
3. Observability that must be on the path lives inside the gateway (counters, timing
   headers), not behind another port.
4. Adding a component to the direct path requires a before/after measurement and a
   new ADR.

## Alternatives

- Trace everything through the proxy: uniform metrics, but every token passes an extra
  HTTP hop and a process that can die.
- Instrument only the backend: no proxy, but backend-specific metrics cannot be
  compared across engines.

## Consequences

- Direct-path latency equals engine latency plus one HTTP hop.
- Metrics are per-service; a global view needs aggregation at collection time.
- `traceproxy` remains useful for "why is this answer slow" sessions without becoming
  a dependency.
