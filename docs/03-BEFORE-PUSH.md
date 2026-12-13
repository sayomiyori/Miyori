# 03 — BEFORE PUSH, BEFORE TESTS

> **Historical pre-publication note (2026-12-10) — superseded by `CURRENT-STATE.md` and `ADR-0010` (2026-12-13).**
> `sayomiyori/Miyori` is already published (`main`), the repository layout is unified in [PROJECT-MAP.md](../PROJECT-MAP.md), and `LibreChat` is replaced by `web/` (Miyori Studio PWA). Kept for `.env` / secret-generation reference only.

## Where the repo actually is

The Miyori working tree — the one with 55 staged files and zero commits — is not on this
machine. The handoff says `C:\Users\flamx\.t3\projects\miyori`. What is on this box:

- `E:\Work\Miyori` — this config tree. No `.git`, no application code.
- `E:\Work\miyori-handoff` — docs only: handoff notes, project docs, two PowerShell gates,
  and `STAGED-INDEX.txt`. No source, no index, no history.

So there is nothing here to commit *into*. Two clean paths, pick one and I execute it:

**Path 1 — drop the real repo here.** Copy the tree (`.git` included) to `E:\Work\Miyori`.
I then merge this config tree into it, run the gates, and make one commit locally. No push.

**Path 2 — this becomes its own repo.** `git init` here, one initial commit, and it lands
upstream as a subtree or a sibling config repo. Correct if you want the rig versioned
separately from the daemon.

Either way: no commit until you name the path. Then the commit is local, and pushing is a
separate instruction.

## What I need from you — values

Nothing below can be guessed, and a guessed one is a silent failure later.

### Secrets (generate, do not invent)

| Variable | Where it goes | Generate |
|---|---|---|
| `MIYORI_PASS` | `config/miyori/miyori.env`, LibreChat `.env` | `openssl rand -base64 24` |
| `JWT_SECRET` | LibreChat `.env` | `openssl rand -hex 32` |
| `JWT_REFRESH_SECRET` | LibreChat `.env` | `openssl rand -hex 32` |
| `CREDS_KEY` | LibreChat `.env` | `openssl rand -hex 32` |
| `CREDS_IV` | LibreChat `.env` | `openssl rand -hex 16` |
| `MEILI_MASTER_KEY` | LibreChat `.env` | `openssl rand -hex 16` |
| `LITELLM_MASTER_KEY` | LibreChat `.env` | `openssl rand -hex 32` |
| `LITELLM_KEY` | LiteLLM server and LibreChat `.env` | same value in both |
| `OBSCURA_MCP_TOKEN` | LibreChat `.env`, MCP `.env` | `openssl rand -hex 32` |
| `MIYORI_BASE` | LibreChat `.env` | gateway/agent URL as seen from inside the container |

### Reviews lane (paid models)

| Variable | Meaning |
|---|---|
| `QWEN_API_BASE` | provider base URL for the review models |
| `QWEN_API_KEY` | the key |
| `QWEN_REVIEW_MODEL` | exact model id for the heavy review pass |
| `QWEN_REVIEW_FAST_MODEL` | exact model id for the cheap pass |

I have no model ids for qwen4. They come from the account's model list, not from me.

### 1C production

| Variable | Meaning |
|---|---|
| `ONEC_BASE` | published OData base, e.g. `https://1c.example/odata/standard.odata` |
| `ONEC_USER` / `ONEC_PASSWORD` | service account, read-only rights |
| `ONEC_ENTITIES` | comma list of entity sets the model may touch. Empty = refuses everything, by design |
| `ONEC_ALLOW_WRITE` | `0` until you name the exact write path you want |

### Hardware and paths

| Value | Meaning |
|---|---|
| weight paths (3 × `FILL:` in `config/miyori/profiles.json`) | absolute paths to the files the registry will launch |
| GPU indices | which index is card-1 (site), card-2 (content), agent card. I assumed 0/1/2 |
| `MIYORI_WORKSPACE` | host directory the docs/files/shell sidecars may touch |
| `COMFY_OUTPUT_DIR` | where ComfyUI writes results |
| ComfyUI workflow exports | replace `config/mcp/workflows/template_*.json` with real API-format exports from the box |
| `DOMAIN_CLIENT` / `DOMAIN_SERVER` | the public origin, if a tunnel or reverse proxy terminates TLS |

### Imported vs local

`config/librechat/librechat.yaml` uses `host.docker.internal:8775` for the gateway. That is
correct when Miyori runs on the same host. If the gateway runs on another machine, replace
`MIYORI_BASE` with its reachable origin and add that `host:port` to
`mcpSettings.allowedAddresses`.

## What I need from you — access

To run the tests rather than describe them:

1. A shell on the server with Docker and Compose v2.
2. Node 24.22+ on the server only if an MCP server runs under `npx` (Playwright, filesystem).
3. The model files on disk, or a running engine to point `MIYORI_BASE` at.
4. Network from the server to the 1C publication and to the review provider.
5. Confirmation that ports 8080, 8775, 9101-9105 and 4000 are free on that host.

## Verification gates, in the repo's own terms

The Miyori repo says every change ships with a test run and a report. For this tree the
gates are:

```bash
# 1. syntax of everything shippable
python -m compileall -q config/mcp/miyori_mcp bench
python - <<'PY'
import json, glob, yaml
for p in glob.glob('config/**/*.json', recursive=True):
    json.load(open(p, encoding='utf-8'))
for p in glob.glob('config/**/*.y*ml', recursive=True):
    yaml.safe_load(open(p, encoding='utf-8'))
print('json+yaml ok')
PY

# 2. no secrets in tracked files
gitleaks dir . --redact

# 3. the stack actually boots
cd config/librechat && docker compose config -q

# 4. the three pieces answer: UI, agent, gateway
curl -s -o /dev/null -w 'librechat %{http_code}\n' http://127.0.0.1:8080/
curl -s -o /dev/null -w 'agent     %{http_code}\n' http://127.0.0.1:9444/v1/models
curl -s -o /dev/null -w 'gateway   %{http_code}\n' http://127.0.0.1:8775/hub

# 5. numbers, then behaviour
AGENT=http://127.0.0.1:9444 UI=http://127.0.0.1:8080 RUNS=3 ./experiments/02-three-way/run-c.sh
```

Gate 3 is the one that catches a YAML typo before it costs an hour. Gate 1 already passes
on this machine; gates 2 and 3-5 have not run here.

## Order of operations

1. You name the path (1 or 2) and hand over the values.
2. I fill the three `.env` files, keep them mode 600, and make sure nothing with a value
   is tracked.
3. I merge into the repo under your chosen path and commit locally — one commit, message
   listing what landed.
4. Gates 1-4 run. Gate 5 runs after the stack is up.
5. Push only on a separate instruction, after the gate E check in `06-SECURITY-AND-BLOCKERS`.

## What is already clean

`.gitignore` covers `.env`, `config/**/.env`, `data/`, `data-lab/`, `__pycache__`.
`.gitattributes` forces LF, matching the repo's `eol=lf` contract. No value-bearing file
exists in this tree — every secret is an empty `=` in an `.example`.
