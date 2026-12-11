# AGENTS.md — rules for coding agents in this repository

This file is for any autonomous or semi-autonomous coding agent (OpenCode, Codex CLI,
Claude Code, Cursor, OpenHands, ...) working on Miyori.

## Before you change anything

1. Read `ARCHITECTURE.md` (contracts) and `CURRENT-STATE.md` (what is real).
2. Check `TASK-QUEUE.md` — the task you were given should exist there; if it does
   not, add it before starting.
3. Inspect the code you are about to touch, including its tests.
4. State a minimal plan: files, expected effect, how you will verify.

## Hard rules

- **Never weaken the context policy.** The platform default is 524K tokens; a
  request that does not fit is rejected, never silently truncated or summarised
  without telling the caller.
- **Never put secrets in tracked files.** Passwords, tokens and keys live in
  `config/miyori.env` (mode 600) or the environment. `agent/mcp.json` is ignored by
  git; if a secret ever lands in a tracked file, treat it as leaked and rotate it.
- **No silent fallbacks on the request path.** A missing model, a broken alias, an
  unset password must produce an explicit error.
- **No extra process on the direct path** (client → gateway → model). A proxy, a
  cache or a normaliser there needs a measurement first and an ADR after.
- **Small diffs.** Do not reformat files you are not changing, do not rename public
  functions as a side effect, do not add dependencies without one line of
  justification in the commit body.
- **Windows compatibility.** Code must import on Windows: guard `fcntl`, `os.killpg`
  and `bash` usage, or document the platform requirement where it cannot be guarded.
- **Never probe a PID with signal 0 on Windows.** `os.kill(pid, 0)` is
  `TerminateProcess` there: the liveness check kills the process. Use
  `registry._alive()` and `registry._terminate()` instead of raw `os.kill`.

## Tests

Every change that touches `models/registry.py`, `agent/*` or `gateway/*` ships with a
test. Run before you claim success:

```bash
python -m pytest -q
python -m compileall -q agent gateway models hub traceproxy bin
```

A green suite is necessary, not sufficient: report what you actually executed, what
you observed, and what you could not verify (no GPU, no engine, no network).

## Reporting

Finish with four sections:

1. **Changed** — files, one line each.
2. **Verified** — command, output, or HTTP response.
3. **Not verified** — and why.
4. **Next** — the smallest sensible follow-up.

## Never

- Commit, tag or push without an explicit instruction from the maintainer.
- Delete or rewrite `docs/decisions/` history; supersede with a new ADR.
- Add telemetry, analytics or outbound calls on behalf of the user.
