# ADR-0009 — Streamable-HTTP MCP (`Obscura --slim`), single-GPU native Vision (`GPU 0`), and `GPU 1` exclusion

- Date: 2026-12-12
- Status: accepted
- Supersedes: ADR-0004 (MCP over stdio first)
- Keeps: ADR-0002 (512K context policy), ADR-0003 (no proxy on direct path), ADR-0006 (one model id; capabilities behind the agent)

## Context

Three constraints surfaced after `0.1.0`:

1. **Strict card ownership on the reference installation**: `GPU 0` exclusively hosts the agent's `seppia` (`Qwen4-35B-A3B`) engine; `GPU 1` hosts an independently managed workload that Miyori must never declare, touch, start, or evict; `GPU 2` hosts `ComfyUI` for content generation. The prior `T-3.5` profile (`qwen-vl-27b` on `GPU 1`) violated that boundary.
2. **Native Vision inside `seppia` on `GPU 0`**: `Qwen4-35B-A3B` and `seppia` (`v0.6.4`+) support `--vision <mmproj-path>` with `--quant vision=int8`, keeping the vision tower (`~451 MiB`) in Pinned Host RAM (`+0 MiB` permanent VRAM) and streaming layers through a tiny temporary buffer on `GPU 0` only during image encoding. `seppia serve [MODEL]` takes `MODEL` as a positional argument right after `serve`, followed by `--vision <PATH>` and `--model-id <NAME>`.
3. **Disconnected HTTP MCP fleet (`T-3.4`) and browser token tax**: `config/mcp/` runs FastMCP sidecars and `Obscura --slim` over Streamable-HTTP, while `agent/mcp.py` only spoke stdio. Meanwhile, `@playwright/mcp` injects 11–14K schema tokens per turn, whereas `Obscura --slim` advertises 9 tools (~940 tokens) on a ~57 MB Rust + V8 runtime.

## Decision

1. **`GPU 1` is untouched by Miyori.** `profiles.json` declares only `GPU 0` (`qwen4-35b-a3b`, `qwen4-35b-a3b-1m`) and `GPU 2` (`comfyui`).
2. **Native Vision runs inside `seppia` on `GPU 0`.** When `mmproj` is present on disk, `_cmd_seppia()` passes positional `MODEL`, `--vision <path>`, `--quant kv=<kv>,vision=<vq>`, and `--model-id <alias>`; `agent/core.py` and `agent/app.py` pass multimodal `image_url` blocks through without stripping them.
3. **`agent/mcp.py` supports both `stdio` and persistent `streamable-http`** (`2025-06-18`) with `TCP_NODELAY`, `${ENV_VAR}` header/auth expansion, `Mcp-Session-Id` tracking, and saving MCP `type: "image"` blocks under `workspace/media/` instead of dumping base64 into prompt history.
4. **`Obscura --slim` (`browser-fast`) is the default agent browser**, pinned to `127.0.0.1:9100` in Docker Compose; `@playwright/mcp` (`browser`) is disabled from eager loading and retained as an opt-in fallback.

## Alternatives

- Keep Vision on `GPU 1` (`qwen-vl-27b`): conflicts with its independent workload.
- Replace `seppia` with `llama.cpp` on `GPU 0`: loses 3–5× decode speed and breaks the 512K context budget on 24 GiB VRAM.
- Keep `agent/mcp.py` stdio-only: leaves the `config/mcp/` FastMCP fleet and `Obscura` disconnected from `miyori-agent`.

## Consequences

- `agent/mcp.py` handles both `command` (stdio) and `url` (streamable-http) server specs.
- Docker sidecars in `config/mcp/docker-compose.yml` bind strictly to `127.0.0.1` (honouring `T-1.7`).
- `bin/sync-mcp.sh` exports both `stdio` and `streamable-http` entries into `agent/mcp.json`.
