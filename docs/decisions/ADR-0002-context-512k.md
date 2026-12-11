# ADR-0002 — Platform context default is 512K, per-model ceilings allowed

- Date: 2026-12-10
- Status: accepted

## Context

Several models with different real windows serve one workspace. Clients (chat UI,
agent, any OpenAI client) need one predictable budget, and the budget must be
interactive on a single 24 GB card.

Measured on one RTX 3090 with a 35B-class MoE model, 4-bit weights, 2-bit KV cache:

| Window | Prefill tok/s | TTFT | Decode tok/s |
|---:|---:|---:|---:|
| 32K | 7 315 | 4.4 s | 203 |
| 256K | 6 149 | 41.6 s | 205 |
| **512K** | 5 173 | **98.8 s** | 167 |
| 1M | 3 834 | **266.4 s** | 166 |

Decode is flat; time to first token is not. The 1M mode was verified to work (needle
retrieval 2/2 at 1 021 463 tokens), so the constraint is latency, not capability.

## Decision

1. Platform default context budget: **524 288 tokens** (`MIYORI_CONTEXT_DEFAULT`).
2. A profile may declare `context.default` and `context.max`; `default` may not
   exceed `max`; a profile without a `context` block inherits 512K/512K.
3. A request whose prompt plus `max_tokens` exceeds `max` is **rejected** with
   `context_exceeds_model_limit`. Silent truncation is forbidden.
4. The engine's `max_model_len` from `GET /v1/models` is the source of truth; a
   mismatch with the profile is a state error, not a number to adjust quietly.
5. A 1M profile ships in the example catalog, disabled and marked optional.

## Alternatives

- Default 1M: every request pays a multi-minute prefill on long inputs, which makes
  the workspace feel broken on the first long document.
- Default 256K: safe everywhere but throws away a third of the window that is
  actually usable at interactive latency.
- No platform default, per-model only: clients would have to know each model, and
  every new client would reimplement the guess.

## Consequences

- All clients share one number; the UI can show "budget: 512K, ceiling: 1M" honestly.
- The agent must manage its own history: at 512K, a long session plus tool output can
  approach the ceiling. Summarisation belongs to the coordinator (ROADMAP Phase 2),
  not to the engine.
- Prompt-size estimation in `agent/core.py` is a heuristic (characters / 3.5); it
  fails early on purpose and must not be treated as a tokenizer.
