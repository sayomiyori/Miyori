# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-13**, Windows bench (`D:\Programming\Miyori`, `sayomiyori/Miyori` branch `main`) + read-only audit of `hardpro-llm`.

## Done in this session (`T-1.10`)

- **Local repo sync:** Cloned `sayomiyori/Miyori` at `3dc5c6e` into `D:\Programming\Miyori`; fast-forward pulled `D:\Programming\LLM\qwen4-35b-a3b-lab` from `16cf657` to `8d16012` (Stages 1–25, BAR1 P2P, QEngine + DFlash2, HumanEval 164, `seppia main` cu135, `SC117 UD-IQ4_XS`).
- **Live rig check & cutover (`hardpro-llm`, 2026-12-13):**
  - **`~/miyori-repo/.venv`** passed **`163 passed, 2 skipped`** (Python 3.12.3, `compileall` exit 0) and `web/.next` is built on disk.
  - **`T-1.2` done:** `config/miyori/miyori.env` (`chmod 600`) and `agent/mcp.json` (`bin/sync-mcp.sh`) populated in `~/miyori-repo`; `bin/miyori-model.py check` -> `ok: true, problems: []`; all four user systemd units (`miyori-agent` `:9444` with `ExecStartPre=miyori-model.py check`, `miyori-hub` `:9443`, `miyori-web` `:8080`, `miyori-gateway` `0.0.0.0:8775`) are `enabled` (`Linger=yes`) and `active`, survived `systemctl --user restart`, and legacy `hardpro-{agent,hub,gateway}` were stopped/disabled. Protected production services (`hardpro-openwebui :8765`, `hardpro-catalog :8767`, `hardpro-widget :8766`, `hardpro-seppia-brain :8003`, `hardpro-3d-factory :8188`, `hardpro-trace :9090`, reverse SSH tunnels) and `GPU 1` stayed untouched and active.
  - **`T-3.5` done & `GPU 0..2`:** `GPU 0` (`20,225 MiB` after restore; `20,337 MiB` on initial Vision check): `seppia v0.6.4` on `:8003` (`512K`, `["text","image"]`); `--vision` defaults to `auto` and loads `mmproj-BF16.gguf` — live PNG test returned `'red'` (`HTTP 200`, `116.0 ms`, VRAM unchanged). `GPU 1` (`4 MiB`): idle/untouched (`ADR-0009`). `GPU 2` (`22,009 MiB`): `Strata` `:8095` (`21,668 MiB`) + idle `ComfyUI 0.46.0` `:8188` (`256 MiB`).
  - **`T-1.3` done:** Verified live `512K` (`:8003`) and `1M` (`qwen4-35b-a3b-1m` on `:8013`, `max_model_len=1048576`) registry parity (`MATCH=True`) and `>512K` refusal (`context_exceeds_model_limit` on ~600K-token live POST to `:9444`), then restored `:8003`.
  - **`3dc5c6e` Mermaid live browser QA done:** Verified via ephemeral stack (`:18080`) for SVG preservation across `light` -> `dark` (`Разработка кода (Hardcore Dev)`) -> `light` (`Чистый фокус (Минимализм)`) theme preset switches with `0` console errors and `0` post-login HTTP 4xx/5xx responses.
  - **`T-1.11` done (`f59008d`, `6ad03b6`):**
    - Wired `mcp-comfy` (`:9102`) & `/api/media/generate` (`mode=image|video|upscale`) to unified `GPU 2` `media_router` (`127.0.0.1:8180`, keeping direct ComfyUI fallback), aligned container UID/GID (`1000:1000` + `HOME=/tmp`) so `/out` and `/workspace` are writable, updated `comfyui` external profile (`:8180 /health`), and added opt-in `qwen4-35b-a3b-sc117` in `config/miyori/profiles.json`.
    - Live `GPU 2` eval (`flux2-klein` `2.948 s`, `pulse2x` `0.386 s`, `/api/media/generate` `HTTP 200`, `minimax-h3` `22.079 s` H.264+AAC, `z-image-turbo` `15.028 s` cold / `7.767 s` warm, `wan2.2-a14b` `47.189 s`, restored `daily`), verified by `seppia :8003` Vision + `mcp-media :9104` `analyze_video` + `ffprobe`.
    - Live `GPU 0` `Stock UD-IQ4_XS` (`37.3 ms` TTFT, `628.6 tok/s`, **`5/5`** agent tool+Vision tasks in `6,159.5 ms`) vs `SC117 UD-IQ4_XS` (`37.3 ms` TTFT, `647.0 tok/s`, **`5/5`** tasks in `6,067.4 ms`), leaving `GPU 1` untouched at `4 MiB`; full report in [`benchmarks/0.2/t111-comparative-eval.md`](benchmarks/0.2/t111-comparative-eval.md).
- **Source-of-truth reconciliation (`ADR-0010`):**
  - Added [`docs/decisions/ADR-0010-settled-stack-and-source-of-truth.md`](docs/decisions/ADR-0010-settled-stack-and-source-of-truth.md), updated [`examples/systemd/miyori-agent.service`](examples/systemd/miyori-agent.service) (`ExecStartPre`), and added [`examples/systemd/miyori-web.service`](examples/systemd/miyori-web.service) (wired into `miyori-gateway.service`).
  - Rebuilt `PROJECT-MAP.md` and reconciled `DECISIONS.md`, `CURRENT-STATE.md`, `ARCHITECTURE.md`, `TASK-QUEUE.md`, `ROADMAP.md`, `DEVELOPMENT.md`, `SECURITY.md`, `README.md`, `README.ru.md`, `assets/dashboard/badge-tests.svg`, `docs/08-PWA-UI-SPEC.md`, and `docs/08-STACK-BOM.md`, marking `docs/00-STACK.md`, `01-WIRING.md`, `03-BEFORE-PUSH.md`, and `07-RIG.md` as historical.
  - Fixed Windows system HTTP proxy interception on loopback/LAN model & provider URLs in `agent/providers.py` and `agent/core.py` (`trust_env=not _is_local_url(...)`) with regression test in `tests/test_providers_projects_effort.py`.

## Verified

```
Windows (D:\Programming\Miyori, Python 3.14.0, 2026-12-13):
python -m pytest -q                                                    -> 161 passed, 4 skipped (without NO_PROXY)
python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp -> exit 0

Linux (hardpro-llm, ~/miyori-repo/.venv, Python 3.12.3, 2026-12-13):
python -m pytest -q                                                    -> 163 passed, 2 skipped
python -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp -> exit 0
docker compose -f config/mcp/docker-compose.yml config -q              -> exit 0
MIYORI_MODELS_FILE=config/miyori/profiles.json bin/miyori-model.py check -> ok: true, problems: []
systemctl --user is-active miyori-{agent,hub,web,gateway}              -> active / active / active / active
GET :9444/healthz, :9443/healthz, :8080/, :8775/, :8775/agent/healthz, :8775/hub/healthz, :9444/api/telemetry, :8775/agent/api/telemetry/prometheus -> HTTP 200
T-1.11 GPU 2 live eval (mcp-comfy :9102 -> media_router :8180)         -> flux2-klein 2.948s, pulse2x 0.386s, minimax-h3 22.079s, z-image-turbo 7.767s warm, wan2.2-a14b 47.189s, daily restored
T-1.11 GPU 0 Stock vs SC117 eval (:8003 + :9444 + Vision)              -> Stock 628.6 tok/s 5/5 (6.16s) vs SC117 647.0 tok/s 5/5 (6.07s); GPU 1 untouched (4 MiB)
T-1.3 (512K :8003 + 1M :8013 parity & 600K live POST refusal)          -> MATCH=True, context_exceeds_model_limit
3dc5c6e Mermaid live browser QA (light -> dark -> light presets)       -> SVG preserved, 0 console/4xx/5xx errors
```

## Not verified

- Physical box reboot recovery (all 4 `miyori-*` user units verified across `systemctl --user restart` with `Linger=yes`; full host reboot deferred to a maintenance window).
- `tela-full` (`minimax-h3-fast`/`seedvr2`) and creative upscalers (`dat2`/`kandinsky-sr`/`artegra-dehalo`) live MCP runs (only `daily` + `comfy` ran live in `T-1.11`).
- Maintainer host ops (`O-1`..`O-3` credential rotation, `ufw` LAN decision, image digests).

## Next step

1. **`T-3.1`:** Interactive per-tool approval UI (`ApprovalDialog` in `web/` wired to backend `permission_mode` / tool gating) or **`T-2.1`** (durable turn state in `agent/`).

## Two machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on, break work by area (the rig owns measurements and systemd runtime state, the bench owns code, docs, and config), never leave one machine with uncommitted edits while working on the other. Full rules: `DEVELOPMENT.md` ("Two machines").

## Traps already hit

| Symptom | Cause | How not to repeat |
|---|---|---|
| `test_thinking_effort_demeanor_and_providers_orchestrator` fails with `HTTP 503` on Windows | Windows system HTTP proxy intercepts `127.0.0.1` inside `httpx.AsyncClient` | Fixed in `agent/providers.py` and `agent/core.py` via `trust_env=not _is_local_url(...)`; keep `trust_env=False` for loopback calls |
| `GPU 2` `ComfyUI` generation cannot use full 24 GiB VRAM | `Strata` (`:8095`) holds `21.7 GiB` on `GPU 2` alongside idle `ComfyUI` (`256 MiB`) | Stop `Strata` on `GPU 2` before heavy `ComfyUI` image/video runs |
| Stopping `hardpro-openwebui` (`:8765`) during cutover breaks SpaceWeb | System unit `hardpro-mobile-webui` reverse-tunnels `127.0.0.1:8765` to SpaceWeb | Leave `hardpro-openwebui` (`:8765`) untouched; cut over only `:8775/:9444/:9443/:8080` |
| Windows process dies when "checked" | `os.kill(pid, 0)` is `TerminateProcess` on Windows | use `registry._alive()` |
| `AttributeError: killpg` on Windows | POSIX-only API used unconditionally | use `registry._terminate()` |
| `stop()` hangs ~15 s, then reports success | the child is a zombie (`kill(pid,0)` still succeeds) | `_proc_state()` treats `Z` as dead; `_reap()` after termination |
| `running()` keeps a record of a dead model | liveness said "alive" because the pid lingered as a zombie | same fix; the record is pruned by `_prune()` |
| `pytest` prints no summary | `-q` in CLI plus `addopts = -q` = `-qq` | run `python -m pytest -q` with no `addopts` |
| a JSON written by PowerShell reads as empty | `Set-Content` writes a UTF-8 BOM, `json.loads` rejects it | `encoding="utf-8-sig"` in every file reader that may see a Windows writer |
| a merge reports a conflict in `.gitattributes` | unrelated histories both added the file | resolve as a superset and keep `eol=lf` for the tree |
| `.env` edits change nothing in a running container | `docker compose restart` keeps the old environment; only `up -d` recreates | after editing `.env`, run `docker compose up -d <service>`, not `restart` |
| engine answers `no route for POST /v1/v1/chat/completions` | `MIYORI_MODEL_BASE` already ended in `/v1` and the agent appends its own path | base URL without `/v1` |
