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

## Tests

```bash
python -m pytest -q          # 38 tests
python -m compileall -q agent gateway models hub traceproxy bin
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
  "backend": "llamacpp",           // llamacpp | vllm | external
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

## Commit messages

`<area>: <what changed>` — imperative, lowercase, no trailing period. Body explains
the why and the verification command. One logical change per commit.
