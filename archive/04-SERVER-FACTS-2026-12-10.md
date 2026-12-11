# 04 — SERVER FACTS (2026-12-10, read from the box itself)

Everything below was read over SSH from `hardpro-llm` (`192.168.88.202`, user
`hp_local_llm`) on 2026-12-10. Nothing here is from the handoff, which describes a
different, sanitised tree.

## Hardware

- 3 × RTX 3090, 24 576 MiB each (indices 0, 1, 2).
- `/srv/models/weights/` is a real mount with the catalogs in place.

## Live services (systemd --user)

`hardpro-hub` (9443), `hardpro-agent` (9444), `hardpro-gateway` (8775, LAN entry),
`hardpro-trace` (9090), `hardpro-openwebui` + `hardpro-media-vision`, `hardpro-3d-factory`
(ComfyUI on 8188), `hardpro-catalog`, `hardpro-ai-control`, `hardpro-flowise`,
`hardpro-onec-link`, `hardpro-widget`, `hardpro-stage-link`.

## Ports already taken

`8003`, `8013`, `8083`, `8188`, `8765-8768`, `8775-8778`, `9090`, `9443`, `9444`,
`11434`, `18765`, `18771`, `18865`, `18935`.

Free and therefore safe for the rig: **8080** (LibreChat), **9101-9105** (MCP sidecars),
**3000** (Obscura), **4000** (LiteLLM), **18789** (OpenClaw), **27017** (Mongo).

## Deployed tree

`~/hardpro/` is a deployed install, not a git worktree. The repo is the Windows tree
`E:\Work\Projects\hardpro-corner`. `install.sh` copies files in; it does not pull.

## Weights that matter to this rig

| Path | What |
|---|---|
| `/srv/models/weights/coding/Qwen4-35B-A3B-UD-IQ4_XS` | the 35B-A3B 4-bit candidate for the agent brain |
| `/srv/models/weights/coding/Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS` | smaller quant, more room for context |
| `/srv/models/weights/coding/Qwen3.8-27B-UD-Q5_K_M.gguf` | current main local model |
| `/srv/models/weights/coding/Huihui-Qwen3.8-27B-abliterated-Q5_K.gguf` | what the roles actually point at |
| `/srv/models/weights/coding/Qwen3.8-Flash-Next-UD-IQ4_XS` | 89 GB of shards, `--fit on`, spills to RAM |
| `/srv/models/weights/hardpro-media/mmproj-qwen3.8-27b-f16.gguf` | vision projector |
| `/srv/models/weights/coding/dflash2-qwen4-35b` | second candidate, untested here |

## What this corrects in `config/miyori/profiles.json`

- `FILL:/models/qwen4-35b-moe-Q4_K_M.gguf` does not exist. The real IQ4_XS directory is the
  one above; the file inside it is a shard set, not a single `.gguf`.
- The live `models/profiles.json` on the box already declares `ailab-abliterated-27b` on GPU 1
  with `autostart: true` for every role, plus a vLLM manager on GPU 0 (port 8000, outside the
  catalog). Those entries stay; the new profiles are additions, not replacements.
- The default `n_ctx` in the live catalog is 16 384, not 524 288. The 512K platform default
  applies to a profile that declares it; qwen4-35b at IQ4_XS fits ~20 GB, so a 24 GB card can
  hold it with a large context, but the number must be measured on the box, not assumed.

## Existing pieces the rig should reuse, not rebuild

- **1C**: `util/onec-mcp` is already a full MCP server with `ONEC_MODE=readonly|write|admin`,
  OData allow/deny globs, a document-posting HTTP service, audit and row limits. Its `.env`
  is not created yet. Do not replace it with the `onec_srv.py` in this tree; point the rig at
  theirs.
- **ComfyUI**: `hardpro-3d-factory` already serves `:8188`. The `comfy` sidecar only needs the
  URL and the workflow exports.
- **Open WebUI**: runs on 8765-8768 behind the gateway. LibreChat on 8080 sits beside it, not
  in place of it, until topology A or B is chosen.
- **Trace proxy**: `:9090` already records real tok/s and TTFT for the hub board. That is the
  instrument to use when comparing topologies, not a second benchmark harness.

## Secrets

`~/hardpro/config/rig.env`, mode 600. 12 generated, 13 owner-supplied blanks, plus 15 rig
constants (ports, model base, context). Contract in `ai-hub/SECRETS.md`, generator in
`ai-hub/bin/gen-secrets.sh`.

## Done on the box, 2026-12-10

- **Cards cleared.** Killed `seppia serve` on 8003 and on 8013 (unbound), and `strata` on
  8095. Disabled `hardpro-models.service` and `hardpro-media-vision.service` so nothing
  relaunches a role. GPU 1 now 4 MiB, GPU 2 578 MiB (ComfyUI only).
- **One brain on card 0.** `seppia v0.6.4`, stock `Qwen4-35B-A3B-UD-IQ4_XS`, drafter
  `dflash2` with `dflash2-radix`, `--quant kv=seal2`, `--embed-host`, `--ctx 524288`,
  `--model-id qwen4-35b-a3b`, `--device 0`, listening `0.0.0.0:8003`, 20 166 MiB used.
  `/v1/models` reports `max_model_len: 524288`.
- **Measured** (single stream, 279 tokens): TTFT 20 ms, decode 111 tok/s.
- **Thinking must be off for agent work.** Default request spent 156 of 300 tokens on
  `reasoning_tokens`; with `chat_template_kwargs: {"enable_thinking": false}` reasoning is 0
  and content is 8 tokens. Written into `rig.env` as `MIYORI_CHAT_TEMPLATE_KWARGS`.
- **Catalog updated**: `qwen4-35b-seppia` now external on GPU 0 with `n_ctx 524288`;
  `roles.agent` and `roles.chat` point at it; every profile has `autostart: false`; a backup
  of the previous catalog was written beside it.
- **Reproducible, not self-starting**: `~/hardpro/bin/seppia-brain.sh` plus
  `hardpro-seppia-brain.service`, unit intentionally left `disabled`.
- **Node**: `~/hardpro/tools/node` is already `v24.22.3`. Nothing to update.
- **ComfyUI**: alive on `127.0.0.1:8188`, pinned to card 2 by unit UUID. Its `checkpoints`
  and `diffusion_models` directories are empty, so it answers but cannot generate yet.
- **1C**: `hardpro-onec-link` tunnel is up on `127.0.0.1:18771`, but the far end closes the
  connection with an empty reply and the `hp-onec-llm` account refuses exec, so the real
  OData path cannot be discovered from here. `util/onec-mcp/.env` created from the example,
  mode 600, `ONEC_MODE` still blank (defaults to readonly in code).
