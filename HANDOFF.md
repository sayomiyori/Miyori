# HANDOFF

Living handoff, not an archive. Overwritten at the end of every session. The archival
handoff packs (for chat or another machine) are separate and do not replace this file.

Updated: 2026-12-11, Windows bench, branch `main`, pushed to `origin/main` at `e607a87`
(then the T-3.3 commit on top). Two trees welded: the home line (`origin/main`, four
commits) and the local rig overlay (`config/`, `experiments/`, `docs/`).

## Done in this session

- **Merge.** `origin/main` merged into the rig tree with unrelated histories: three
  add/add conflicts (`.gitattributes`, `.gitignore`, `README.md`), everything else
  additive by path. README is the upstream document with a Rig-overlay section; the rig
  read order lives in `docs/07-RIG.md`, including which file wins where the two trees
  name the same thing.
- **Rig config aligned with the core code.** `config/miyori/miyori.env.example` named
  `MIYORI_GW_FRONTEND/GW_AGENT/GW_HUB` as URLs — nothing parses those; the gateway reads
  `*_PORT`. Rewritten against the real reads, plus `MIYORI_MODELS_FILE`,
  `MIYORI_MCP_CONFIG`, `MIYORI_ALLOWED_ORIGINS`, `MIYORI_FETCH_ALLOW`,
  `MIYORI_CHARS_PER_TOKEN` and the traceproxy names (`MIYORI_TP_*`).
- `config/miyori/profiles.json`: `policy`/`defaults` mirror `models/profiles.json`; the
  1M profile moved 8003 -> 8013 so the two agent profiles stop sharing a port.
- `bin/sync-mcp.sh`: falls back to `$ROOT/config/mcp/servers.json` and honours
  `MIYORI_MCP_SERVERS`.
- **Scenario C is a run, not a build.** `experiments/02-three-way/run-c.sh` preflights
  both ports, starts `tap.py`, times the agent leg through it, times the browser leg
  against LibreChat, and `report_c.py` assembles `benchmarks/0.3/c-<date>.md` from the
  two JSONs. A failed leg is reported as `missing`, never as zero.
- `bench_three.py`: `--prompt` (one string for both legs), prompt recorded in the JSON,
  `load_targets()` hoists the file-level `_prompt` instead of dropping it.
- **UI decided (ADR-0005).** LibreChat is the only UI; the loop, tools and approvals stay
  in Miyori's agent. `librechat.yaml` lost the `agents` endpoint, `mcpServers`,
  `modelSpecs` that ran a loop, and `toolApproval`; it keeps two custom endpoints and two
  presets, and no longer executes JavaScript in the browser. Topology A/B, the OpenClaw
  variant, the A-vs-B bench and the old deployment snapshot moved to `archive/`.
- **Container hardening.** LibreChat pinned by digest (M7) and published on `127.0.0.1`
  only — a bare `8080:3080` DNATs before ufw's filter, so the UI was LAN-reachable
  regardless of the firewall.
- **T-3.3 done.** `models/__init__.py` imports `api`/`registry` lazily, so
  `from models import registry` no longer needs FastAPI. Three tests.
- **T-1.1 done.** LibreChat -> agent -> seppia streamed and executed a tool call
  (`write_file` produced `workspace/notes.md`). Found on the way: `MIYORI_MODEL_BASE`
  must not carry `/v1` — the agent appends it, and `.../8003/v1` gave
  `no route for POST /v1/v1/chat/completions`.
- Docs: `TASK-QUEUE.md` (`T-1.5C` as baseline, `T-1.8`, `T-3.3`, `T-3.4`), `ROADMAP.md`
  (Phase 1 rows, Phase 6 rewritten to LibreChat), `PROJECT-MAP.md`, `DEVELOPMENT.md`
  two-machine rules, `CURRENT-STATE.md`, `DECISIONS.md` (D17), `docs/07-RIG.md`.

## Verified

```
Windows, .venv, Python 3.14:
python -m pytest -q                 -> 116 passed, 4 skipped in 10.2s
python -m compileall -q agent gateway models hub traceproxy bin   -> clean
MIYORI_MODELS_FILE=config/miyori/profiles.json python -c "from models import registry as r; r.catalog()"
                                    -> 3 profiles (seppia 512K, seppia 1M, comfyui), roles, policy{1024,420}
bin/miyori-model.py check           -> on the rig: clean; on Windows: names the Linux paths
docker compose config -q            -> exit 0 for both stacks; host_ip 127.0.0.1, published 8080
docker manifest inspect <digest>    -> image index resolves; the pin is real, not invented
bash -n experiments/02-three-way/run-c.sh                          -> clean
report_c.py --agent/--ui synthetic  -> agent row + UI overhead table; missing input -> stated gap
git push                            -> main synced with origin/main after every commit
```

Live engine, read from the rig on 2026-12-11:

```
GET http://192.168.88.202:8003/v1/models
{"id":"qwen4-35b-a3b","owned_by":"seppia","max_model_len":524288,"input_modalities":["text"]}
```

Live UI on the Windows bench: `miyori-api` healthy on `127.0.0.1:8080`, config version
1.3.13 accepted, both endpoints and three presets loaded, and the container reaches the
rig engine (`docker exec miyori-api node -e "fetch('http://192.168.88.202:8003/v1/models')"`
returns the same JSON). The five MCP sidecars were removed from that stack and moved to
`config/mcp/docker-compose.yml`.

Linux (before the remediation): 56 passed, 2 skipped, plus 17/17 runtime checks. The
Linux suite still needs a re-run after the merge and the new tests.

## Not verified

- **Scenario C itself** — the timed legs run on the rig (`hardpro-llm`, 3x RTX 3090,
  engine on 8003, agent on 9444). Nothing is served from this Windows box by design;
  see `docs/07-RIG.md`, "Where each piece runs".
- `ui_bench.py` — Playwright selectors and the LibreChat login are rig-side.
- End-to-end model streaming from this tree (T-1.1), systemd units (T-1.2), the context
  ceiling against a real engine (T-1.3).
- `litellm:main-stable` and `h4ckf0r0day/obscura` are still tag-pinned, not digest — no
  verified digest in the tree to pin them to.

## Next step

On the rig: `git pull --rebase`, then `T-1.5C` — one command, two numbers, one ADR for
the UI question. After that T-1.1 closes with the same run, and T-1.2 + T-1.3 are the
remaining exits from Phase 1.

## Two machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on, break work by area (the rig
owns measurements, the bench owns code and docs), never leave one machine with
uncommitted edits while working on the other. Full rules and the list of machine-local
files: `DEVELOPMENT.md`, section "Two machines".

## Traps already hit

| Symptom | Cause | How not to repeat |
|---|---|---|
| Windows process dies when "checked" | `os.kill(pid, 0)` is `TerminateProcess` on Windows | use `registry._alive()` |
| `AttributeError: killpg` on Windows | POSIX-only API used unconditionally | use `registry._terminate()` |
| `stop()` hangs ~15 s, then reports success | the child is a zombie (`kill(pid,0)` still succeeds) | `_proc_state()` treats `Z` as dead; `_reap()` after termination |
| `running()` keeps a record of a dead model | liveness said "alive" because the pid lingered as a zombie | same fix; the record is pruned by `_prune()` |
| `pytest` prints no summary | `-q` in CLI plus `addopts = -q` = `-qq` | run `python -m pytest -q` with no `addopts` |
| `git status` shows `AM` on a staged file | working-tree edit on purpose, index kept | expected while the snapshot is frozen; do not `git add` |
| a JSON written by PowerShell reads as empty | `Set-Content` writes a UTF-8 BOM, `json.loads` rejects it | `encoding="utf-8-sig"` in every file reader that may see a Windows writer |
| a merge reports a conflict in `.gitattributes` | unrelated histories both added the file | resolve as a superset and keep `eol=lf` for the tree |
| `.env` edits change nothing in a running container | `docker compose restart` keeps the old environment; only `up -d` recreates | after editing `.env`, run `docker compose up -d <service>`, not `restart` |
| engine answers `no route for POST /v1/v1/chat/completions` | `MIYORI_MODEL_BASE` already ended in `/v1` and the agent appends its own path | base URL without `/v1`; LibreChat custom endpoints DO take the `/v1` |
