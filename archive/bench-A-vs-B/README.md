# bench — A vs B on your own hardware

Nothing here guesses. Two measurements:

- **Numbers** — `bench.py` hits each OpenAI-compatible surface and reports TTFT, decode
  rate, total, tool-call count.
- **Behaviour** — `scorecard.md`, filled by eye in both UIs with the same task list.

`prompts.json` is the single task list; `bench.py` runs the `latency` ones, the scorecard
covers everything.

## 1. Bring both stacks up

```bash
cd config/librechat
cp ../mcp/.env.example ../mcp/.env          # once
docker compose -f docker-compose.lab.yml up -d --build
```

- A → `http://<host>:8090` (`librechat.yaml`, LibreChat owns the loop)
- B → `http://<host>:8091` (`librechat.openclaw.yaml`, OpenClaw owns the loop)

OpenClaw runs on the host, not in the compose file:

```bash
npm install -g openclaw
openclaw onboard --install-daemon
# replace the config with config/openclaw/gateway.json5, then
openclaw doctor
openclaw gateway status           # expect :18789
curl -s -H "Authorization: Bearer $OPENCLAW_GATEWAY_TOKEN" \
     http://127.0.0.1:18789/v1/models
```

If `/v1/models` lists `openclaw/default`, B's UI will connect. If it 401s, the token in
`.env` and the token in the Gateway config are not the same string.

## 2. Numbers

```bash
export MIYORI_PASS=...            # local model
export OPENCLAW_GATEWAY_TOKEN=... # topology B

python bench/bench.py --runs 5 --json bench/run-$(date +%Y%m%d).json
```

Read the table like this:

- `local-baseline` is the model alone — 2 hops, no loop. Everything else is measured
  against it.
- `openclaw` is B *with* the agent run inside the call. The delta is the real cost of
  putting a loop in front of the model.
- Topology A is not in this table on purpose: LibreChat's agent loop has no documented
  programmatic surface, so scripting it would mean reverse-engineering. Its model latency
  is the baseline plus SSE overhead, and its behaviour is what the scorecard judges.

Run each prompt at least 3 times; the first call pays prompt-cache warmup and will lie.

## 3. Behaviour

Open both tabs, walk `scorecard.md` in the same order in each, fill the row when the task
ends. Same prompts, same workspace, same tool fleet — only the loop differs.

## 4. Decide

`scorecard.md` ends with the decision rule. Short version: **B** needs every tool row green,
under ~25% TTFT overhead, tok/s within ~5% of baseline, and a real reason to want policy
tiers or channels. Otherwise **A**.

## Files

| file | role |
|---|---|
| `bench.py` | streaming latency measurement, httpx only |
| `targets.json` | which endpoints, which env var holds the key |
| `prompts.json` | the task list, shared by script and scorecard |
| `scorecard.md` | the behaviour sheet and the decision rule |
