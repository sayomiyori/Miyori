# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-13**, Windows bench (`D:\Programming\Miyori`, `sayomiyori/Miyori` branch `main`) + read-only audit of `hardpro-llm`.

## Done in this session (`T-1.10`)

- **Local repo sync:** Cloned `sayomiyori/Miyori` at `3dc5c6e` into `D:\Programming\Miyori`; fast-forward pulled `D:\Programming\LLM\qwen4-35b-a3b-lab` from `16cf657` to `8d16012` (Stages 1–25, BAR1 P2P, QEngine + DFlash2, HumanEval 164, `seppia main` cu135, `SC117 UD-IQ4_XS`).
- **Live rig check (`hardpro-llm`, read-only 2026-12-13):**
  - `~/miyori-repo` is clean at `3dc5c6e`; `~/miyori-repo/.venv` passed **`156 passed, 2 skipped`** (`10.65s`, Python 3.12.3, `compileall` exit 0) and `web/.next` is built on disk.
  - `GPU 0` (`20,337 MiB`): `seppia v0.6.4` on `:8003` (`512K`, `["text","image"]`); `--vision` defaults to `auto` and already loads `mmproj-BF16.gguf` — live PNG test returned `'red'` (`HTTP 200`, `116.0 ms`, VRAM unchanged at `20,337 MiB`, **`T-3.5` done**). `GPU 1` (`4 MiB`): idle/untouched (`ADR-0009`). `GPU 2` (`22,009 MiB`): `Strata` `:8095` (`21,668 MiB`) + idle `ComfyUI 0.46.0` `:8188` (`256 MiB`). BAR1 P2P `OK` 6/6 pairs.
  - `T-1.3` (`512K` live parity `524288 == 524288` + `assert_fits` refusal on `512K`/`1M`), `bin/miyori-model.py check` (`ok: true`), and `docker compose -f config/mcp/docker-compose.yml config -q` (`exit 0`) verified on `hardpro-llm`.
  - Docker: all 6 `miyori-mcp-*` containers (`:9100..9105`) are `Up` on `127.0.0.1`; `hardpro-gpustack-pilot` is `Up` on `127.0.0.1:18935`.
  - Cutover status: `config/miyori/miyori.env` and `agent/mcp.json` are not yet populated in `~/miyori-repo`, `0` `miyori-*` systemd units are installed yet, and `web/` (`:8080`) is not started; `agent :9444`, `hub :9443`, `gateway :8775` (-> `hardpro-openwebui :8765`), and `trace :9090` still run from `~/hardpro` alongside the protected CPU production contour (`catalog :8767`, `widget :8766`, reverse SSH tunnels including `hardpro-mobile-webui -> :8765`).
- **Source-of-truth reconciliation (`ADR-0010`):**
  - Added [`docs/decisions/ADR-0010-settled-stack-and-source-of-truth.md`](docs/decisions/ADR-0010-settled-stack-and-source-of-truth.md) and [`examples/systemd/miyori-web.service`](examples/systemd/miyori-web.service) (wired into `miyori-gateway.service`).
  - Rebuilt `PROJECT-MAP.md` and reconciled `DECISIONS.md`, `CURRENT-STATE.md`, `ARCHITECTURE.md`, `TASK-QUEUE.md`, `ROADMAP.md`, `DEVELOPMENT.md`, `SECURITY.md`, `README.md`, `README.ru.md`, `assets/dashboard/badge-tests.svg`, `docs/08-PWA-UI-SPEC.md`, and `docs/08-STACK-BOM.md`, marking `docs/00-STACK.md`, `01-WIRING.md`, `03-BEFORE-PUSH.md`, and `07-RIG.md` as historical.

  - Fixed Windows system HTTP proxy interception on loopback/LAN model & provider URLs in `agent/providers.py` and `agent/core.py` (`trust_env=not _is_local_url(...)`) with regression test in `tests/test_providers_projects_effort.py`.

## Verified

```
Windows (D:\Programming\Miyori, Python 3.14.0, 2026-12-13):
python -m pytest -q                                                    -> 155 passed, 4 skipped (without NO_PROXY)
python -m compileall -q agent gateway models hub traceproxy bin        -> exit 0

Linux (hardpro-llm, ~/miyori-repo/.venv, Python 3.12.3 at 3dc5c6e, 2026-12-13):
python -m pytest -q                                                    -> 156 passed, 2 skipped (10.65s; re-run post-push)
python -m compileall -q agent gateway models hub traceproxy bin        -> exit 0
docker compose -f config/mcp/docker-compose.yml config -q              -> exit 0
MIYORI_MODELS_FILE=config/miyori/profiles.json bin/miyori-model.py check -> ok: true, problems: []
POST :8003/v1/chat/completions (16x16 red PNG)                         -> HTTP 200 in 116.0ms ('red', +0 MiB VRAM)
T-1.3 (512K live parity + 512K/1M assert_fits refusal)                 -> MATCH=True, RegistryError raised
```

## Not verified

- Live browser QA of `3dc5c6e` (`web/src/components/MermaidBlock.tsx` theme-switch SVG preservation — only `npm run build` passed on 2026-12-12).
- `T-1.2` (`miyori-*` systemd units + `web/` `:8080` on `hardpro-llm` after populating `config/miyori/miyori.env` & `agent/mcp.json`, keeping `hardpro-openwebui :8765` undisturbed for SpaceWeb), `T-1.3` live `1M` engine boot (`qwen4-35b-a3b-1m`), `T-1.11` (`3dc5c6e` Mermaid browser QA and `GPU 2` ComfyUI generation after freeing `Strata`), and maintainer host ops (`O-1`..`O-3` credential rotation, `ufw` LAN decision, image digests).

## Next step

1. Review and commit/push reconciled docs from `D:\Programming\Miyori` (explicit approval required).
2. On `hardpro-llm`, pull `main` in `~/miyori-repo`, populate `config/miyori/miyori.env` and `agent/mcp.json`, execute `T-1.2` (install `miyori-{agent,hub,web,gateway}.service` without disturbing the protected CPU prod contour, `hardpro-openwebui :8765`, or `GPU 1`), then verify `T-1.11` (`3dc5c6e` Mermaid browser QA, `GPU 2` ComfyUI test after stopping `Strata`).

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
