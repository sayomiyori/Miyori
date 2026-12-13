# DEVELOPMENT.md

## Layout rules

- Flat top-level packages (`agent`, `gateway`, `models`, `hub`, `traceproxy`) —
  imports are `from models import registry`, not `from miyori.models import ...`.
  Keep it that way: the systemd units run `python -m uvicorn agent.app:app` from the
  repository root.
- No package may import `agent` at module import time except the agent itself.
  `registry` and `model_tests` must stay importable without a GPU, without a
  catalog and without network.

## Environment

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
```

Python 3.11+. The test suite does not need a GPU, a model or a network.

## Two machines

The repository is edited from a Windows bench and run on a Linux rig. One branch,
one line of history: `main`. Set this once per clone:

```bash
git config pull.rebase true
git config rebase.autoStash true
git branch -m master main          # only if the clone still says master
git branch --set-upstream-to origin/main main
```

Rules that keep the two trees from fighting:

- Start every session with `git pull --rebase`. End it with a commit and a push; an
  unpushed evening is a divergent evening.
- Never leave a machine with uncommitted edits and go work on the other one. Commit
  or `git stash` before you close the lid; `rebase.autoStash` is a seatbelt, not a
  workflow.
- Break work by area, not by time: the rig owns measurements and run artifacts
  (`benchmarks/`, `experiments/**/*.jsonl`), the bench owns code, docs and config.
  Two machines editing one file in one day is the only real conflict source.
- Machine-local, never committed: `config/*/.env`, `config/miyori/miyori.env`,
  `config/librechat/data/`, `agent/mcp.json`, `agent/providers.json`,
  `models/state.json`, `*.log`, `workspace/`. All of it is in `.gitignore`; if
  `git status` ever shows one of these as tracked, that is a leak, not a file.
- Line endings are normalised by `.gitattributes` (`eol=lf`, CRLF only for
  `*.ps1/*.bat/*.cmd`), so a Windows checkout does not show the whole tree as
  modified.
- A measurement is only portable with its inputs: the dated report under
  `benchmarks/` plus the raw JSON next to it, and the prompt recorded inside the
  JSON. A number without its prompt is not evidence.

## Tests

```bash
python -m pytest -q          # 158 tests: 154 pass, 4 skipped on Windows (set NO_PROXY=127.0.0.1,localhost if a local HTTP proxy is active); 156 pass, 2 skipped on Linux (2026-12-13)
python -m compileall -q agent gateway models hub traceproxy bin
cd web && npm run build
```

Rules:

- One behaviour per test, named after the behaviour, not the function.
- No network, no GPU, no sleeps. Patch module-level paths (`registry.CATALOG`,
  `store.DB`, `tools.WORKSPACE`) with `monkeypatch.setattr`.
- A bug fix ships with the test that would have caught it.

## Environment variables

Everything start-up related is `MIYORI_*`, documented in
`examples/miyori.env.example`. Rules:

- New variable ⇒ add it to the example file and to `README` if it changes
  behaviour a user can observe.
- Never read a secret from a default value. Missing password must produce a `503`,
  not an open door.
- Paths default to `~/miyori/...` so a checkout works with an empty environment.

## Code style

- `from __future__ import annotations` at the top; type hints on public functions.
- Comments explain *why* (an invariant, a trap, a measured fact), never *what*.
- Errors that the caller can act on are exceptions; errors that the model must see
  are `{"ok": false, "error": "..."}` dicts from tools.
- No silent fallbacks in the request path. A truncated prompt, a swallowed HTTP
  error or a hidden retry turns a bug into a wrong answer.

## Adding a tool

1. Function in `agent/tools.py` returning a JSON-serialisable dict.
2. Schema entry in `SCHEMA` with a description the model can act on.
3. Registration in `REGISTRY`.
4. Test in `tests/` for the failure path at least.

## Adding a model profile

```jsonc
"my-model": {
  "label": "My model",
  "backend": "seppia",             // seppia | llamacpp | vllm | external
  "gpus": [0],
  "port": 8003,
  "model_path": "/srv/models/my-model/model.gguf",
  "n_ctx": 131072,
  "vram_mib": 21000,
  "context": { "default": 524288, "max": 131072 },
  "autostart": false
}
```

Then `miyori-model check` — it catches duplicate ports, duplicate GPUs, missing
files and context blocks where `default > max`.

## Gateway and ports

New services take a port from a documented range and are added to `PROJECT-MAP.md`.
Do not add a second proxy on the direct path: measure, then decide (ADR-0003).

## Platform rules

The registry drives real processes, so the platform split is a correctness rule, not
a style preference.

1. **Never probe a PID with signal 0 on Windows.** `os.kill(pid, 0)` is
   `TerminateProcess` there: the check kills what it inspects. Use `_alive()`, which
   dispatches to `OpenProcess` + `GetExitCodeProcess` on Windows.
2. **Never call `os.killpg` unconditionally.** Use `_terminate()`; on Windows it goes
   through `taskkill /PID /T /F`, on POSIX it signals the process group.
3. **Process groups are platform-specific.** `_spawn_kwargs()` returns
   `start_new_session` on POSIX and `CREATE_NEW_PROCESS_GROUP` on Windows. Adding a
   hard-coded kwarg to `Popen` is a regression even if it "works here".
4. **Platform code is tested by dispatch, not by hope.** A new platform branch ships
   with a test that proves dispatch without touching the other platform, plus a real
   test guarded by `skipif(os.name ...)`.
5. **A skipped test is a debt, not a pass.** The POSIX liveness test skips on Windows;
   it must run somewhere before the task is called done.

## Security invariants

1. **State-changing requests authenticated with Basic must carry `X-Miyori-Request`.**
   It is enforced inside the auth dependency (`agent/security.py`), so a new route that
   uses `Depends(auth)` inherits it. Bearer clients are exempt: the token is explicit,
   not ambient.
2. **Every outbound fetch goes through `security.guarded_get`.** It resolves the host,
   refuses non-public answers, re-validates each redirect and pins the connection.
   Calling `httpx` directly from a tool bypasses all of that. `MIYORI_FETCH_ALLOW` is an
   exact hostname list: one entry never covers its subdomains, and a redirect is
   validated on its own.
3. **Never signal a pid without identity.** `stop()` compares the stored start time
   before signalling and refuses when it cannot verify. Do not "fix" the refusal by
   falling back to a plain kill.
4. **Dependencies come from `constraints.txt`.** Installing without `-c constraints.txt`
   means the test run no longer describes what a user gets.
5. **Secrets and session state never enter the tree.** `auth.json`, `*.jsonl`, `.env` and
   database files are ignored; a new artifact type gets an ignore rule in the same commit.

Verification before claiming a platform fix:

```bash
python -m pytest -q                     # expect 154 passed, 4 skipped on Windows (NO_PROXY=127.0.0.1,localhost)
python -m compileall -q agent gateway models hub traceproxy bin tests
```

## Commit messages

`<area>: <what changed>` — imperative, lowercase, no trailing period. Body explains
the why and the verification command. One logical change per commit.
