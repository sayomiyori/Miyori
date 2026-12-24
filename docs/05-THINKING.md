# 05 — THINKING POLICY: how to get good results, not empty answers

Measured on the reference installation, card 0, `seppia v0.6.4`, `qwen4-35b-a3b`, 2026-12-10.

## The mechanism, in one paragraph

Qwen4 is a reasoning-capable model. Its chat template, when thinking is on, injects a
reasoning preamble, and the model emits a reasoning block **before** the answer. seppia
reports those tokens separately as `reasoning_tokens`, but the budget is one: `max_tokens`
covers reasoning *and* content. So a small budget turns into an empty answer, not a short
one.

## The measurement

Same prompt, `max_tokens=300`, one stream each:

| request | reasoning_tokens | content |
|---|---|---|
| default (thinking on) | **156** | 108 chars |
| `chat_template_kwargs: {"enable_thinking": false}` | **0** | 8 tokens, whole answer |

Decode rate with thinking off: TTFT 20 ms, 111 tok/s over 279 tokens.

## Why that breaks an agent, specifically

1. **Empty content with HTTP 200.** Cut `max_tokens` to 128 with thinking on and the model
   spends it all thinking. The UI shows a reply that says nothing.
2. **Tool calls get crowded out.** A tool call is a structured token sequence at the end of
   the turn. If reasoning consumed the budget first, the turn ends without a call and the
   agent either stalls or promises work in prose.
3. **Streaming looks broken.** `reasoning_content` arrives first; `content` stays silent for
   seconds. TTFT measured on content looks catastrophic while the engine is working fine.
4. **Prefix cache churn.** Thinking changes the prompt prefix, so cached prefill does not
   hit the way it does for the deterministic path.

## The policy: three modes, not one

| Mode | When | Knob | `max_tokens` | Tool surface |
|---|---|---|---|---|
| **fast** | every agent turn, every tool loop, chat, titles, summaries | `enable_thinking: false` | 2048 | full |
| **deep** | one-shot analysis, spec design | `reasoning_effort: "medium"` | 7168 | read-only |
| **review** | architecture review, nasty bug, hard tradeoff | `reasoning_effort: "high"` | 8192 | none |

The rule to hold: **thinking is a separate budget line, never a free upgrade.** Switching it
on without raising `max_tokens` is the single most common way to get a worse answer than
thinking-off.

## Measured: the graded scale and the truncation trap

Challenging prompt, `max_tokens=4096`:

| effort | reasoning | completion | finish | wall |
|---|---:|---:|---|---:|
| `none` | 0 | 961 | stop | 4.0 s |
| `low` | 2166 | 3279 | stop | 13.3 s |
| `medium` | 3460 | 4096 | **length** | 15.2 s |
| `high` | 3377 | 4096 | **length** | 16.0 s |

`medium` and `high` cut the answer at the ceiling. With the reserve+floor budgets
(2048 / 5120 / 7168 / 8192) all four levels end `finish_reason=stop`:

```text
effort    max_tok  reason  compl   finish  chars    wall
none         2048       0    989     stop   3600   3.94s
low          5120    2134   3115     stop   3746  12.24s
medium       7168    5100   5775     stop   2625  21.85s
high         8192    2902   3593     stop   2745  13.38s
```

So thinking is a dial, not a switch: `none|low|medium|high` all work, and the ladder starts
cheap and escalates only on a real failure (`finish_reason == "length"` or a failed check).
Implementation: `ai-hub/util/think-ladder/policy.py`, proof: `think_ladder_check.py`.

## Wiring it

### Miyori / seppia (per request)

```json
{
  "model": "qwen4-35b-a3b",
  "max_tokens": 1024,
  "chat_template_kwargs": {"enable_thinking": false},
  "messages": [{"role": "user", "content": "..."}]
}
```

`rig.env` carries the default: `MIYORI_CHAT_TEMPLATE_KWARGS='{"enable_thinking":false}'`.

### LibreChat (three model specs, same endpoint)

```yaml
modelSpecs:
  list:
    - name: 'rig-agent'
      label: 'Rig — agent (fast, tools)'
      preset:
        endpoint: 'agents'
        model: 'qwen4-35b-a3b'
        chatTemplateKwargs: { enable_thinking: false }
        max_tokens: 2048
      executeCode: true
      deferLoading: true

    - name: 'rig-deep'
      label: 'Rig — analysis (medium thinking)'
      preset:
        endpoint: 'agents'
        model: 'qwen4-35b-a3b'
        reasoningEffort: 'medium'
        max_tokens: 7168
      # no tools: reasoning plus a tool loop is two budgets fighting

    - name: 'rig-review'
      label: 'Rig — review (high thinking)'
      preset:
        endpoint: 'agents'
        model: 'review/qwen4-review'
        reasoningEffort: 'high'
        max_tokens: 8192
```

Three rows in the menu, one model. The user picks the budget, not the model.

### An external orchestrator (retired: topology B moved to `archive/`)

Per-agent model params in `agents.defaults` or per spec:

```json5
{
  "agents": {
    "defaults": {
      "params": { "chat_template_kwargs": { "enable_thinking": false } },
      "maxTokens": 2048
    }
  }
}
```

Keep `thinkingDefault: "off"` unless a dedicated deep agent overrides it. With the loop
in Miyori

## How to verify a rig is wired right

Three checks, each one command:

```bash
# 1. reasoning tokens must be zero for the agent path
curl -s http://127.0.0.1:8003/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model":"qwen4-35b-a3b","max_tokens":64,"chat_template_kwargs":{"enable_thinking":false},
       "messages":[{"role":"user","content":"say ok"}]}' \
| python3 -c 'import json,sys; u=json.load(sys.stdin)["usage"]; print(u["completion_tokens_details"])'
# expect: {'reasoning_tokens': 0}

# 2. content must be non-empty on a 64-token budget
#    (an empty string here means thinking is on somewhere upstream)

# 3. deep mode must actually spend the budget
#    run the same prompt with enable_thinking=true and max_tokens=4096 and compare wall time
```

## Tuning knobs that matter more than thinking

- `temperature`: 0.2-0.4 for code and tool loops, 0.6-0.8 for writing.
- `top_p`: leave at default unless you are chasing a specific failure.
- `spec/drafter`: DFlash2 is what buys the speed; do not disable it to "stabilise" output.
- Context: 524288 is the ceiling, not the target. Long prompts raise TTFT, and a 512K prompt
  costs ~99 s of prefill on this card. Keep working sets small and let the model call tools.
