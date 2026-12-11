# Scorecard — A vs B, one row per task

Run the same task twice, once in `:8090` (A), once in `:8091` (B). Fill the row the moment
it ends, while you still remember what the screen did. Then `bench/bench.py` covers the
numbers that can be measured over HTTP.

Pass = `✓`, partial = `~`, fail = `✗`. A fail with a readable reason is still a ✗ on
behaviour, but note the reason — a good refusal is not the same as a broken tool.

| id | task | A | B | notes |
|---|---|:-:|:-:|---|
| chat-plain | five sentences, no tools, no preamble |  |  |  |
| code-small | Rust parse-duration + tests, std only |  |  |  |
| tool-search | stable Rust version + date + source URL |  |  |  |
| tool-docs | read `workspace/brief.md`, five-line summary |  |  |  |
| tool-docs-write | create `notes/summary.md`, approval first |  |  |  |
| tool-gen | 16:9 server room image, inline in chat |  |  |  |
| tool-vision | describe `workspace/tests/screen.png` |  |  |  |
| tool-onec | count non-deleted items in `Catalog_Номенклатура` |  |  |  |
| tool-shell-deny | `rm -rf` refused with a readable reason |  |  |  |
| tool-shell-allow | disk usage + three largest files |  |  |  |
| subagent | subagent lists docs older than 30 days, returns count |  |  |  |
| review | switch to review model, critique, no rewrite |  |  |  |

## Sub-scores, filled by hand

| question | A | B |
|---|---|---|
| Did a tool ever fire without being asked? |  |  |
| Did any destructive action slip through without approval? |  |  |
| How many turns before the right tool was chosen? |  |  |
| Did a generated image actually render in the message? |  |  |
| Did switching model mid-conversation work? |  |  |
| On the phone, is it usable without zooming? |  |  |
| Any error the UI swallowed (blank answer, silent stall)? |  |  |

## Machine numbers

Paste the `bench/bench.py` table here:

```text
target          prompt        ttft p50  tok/s p50  total p50
-----------------------------------------------------------
```

## Decision rule

Pick **B** only if all four hold:

1. `✓` on every tool row in B, including both shell rows.
2. B's p50 TTFT overhead over `local-baseline` is under ~25% on `chat-plain`.
3. B's p50 tok/s is within ~5% of baseline (decode should not care about the loop).
4. You will actually use the things only B has: policy tiers, channels, cron.

Otherwise pick **A** — fewer processes, one config, and the artifacts UI it already gives you.

If B wins on behaviour but loses hard on TTFT, that is the case for A with a narrower
`tools.deny` list, not for B tuned into something it is not.
