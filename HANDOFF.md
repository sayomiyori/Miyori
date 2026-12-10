# HANDOFF

Living handoff, not an archive. Overwritten at the end of every session. The archival
handoff packs (for chat or another machine) are separate and do not replace this file.

Updated: 2026-12-10, Windows, branch `master`, 0 commits, 55 files staged, no remote.

## Done in this session

- `models/registry.py`: platform split for process liveness and termination.
  `_alive_posix` / `_alive_windows`, `_terminate_posix` / `_terminate_windows`,
  `_spawn_kwargs`. `stop()` is now portable; it no longer calls `os.killpg` on Windows
  and no longer probes with signal 0 there.
- Zombie handling found by the Linux run: `_proc_state()` reads `/proc/<pid>/stat`
  and treats state `Z` as dead; `_reap()` collects our own child. Without it `stop()`
  waited out the full timeout on an already-dead process.
- `tests/test_registry_platform.py`: 17 tests, including the signal-0 regression,
  zombie detection, and a real process-tree termination on POSIX.
- T-1.4 executed on a Linux host (Python 3.12.3, isolated venv, repo copied as-is).
- T-1.5 scenarios A and B measured on the rig (3 cold + 3 warm each, zero tool calls,
  VRAM unchanged): agent costs +2025 ms cold and +318 ms warm TTFT, driven by a
  ~13.8k-token system prompt. Scenario C blocked on Docker (not approved).
- T-1.6 done: same MCP server on stdio and HTTP; 0.044 ms vs 0.462 ms per warm call,
  both irrelevant next to the model call; the 42 ms "HTTP is slow" result was a
  `TCP_NODELAY` artifact.
- T-1.7 analysis done: Docker is already installed (GPUStack runs in it); C needs
  approval, not installation. Publish ports on `127.0.0.1` only — DNAT bypasses ufw.
- Docker readiness checklist written (analysis only, nothing installed).
- **Security remediation (2026-12-11):** CSRF header + Origin guard on Basic
  state-changing requests; SSRF destination pinning with per-hop redirect checks;
  process identity verification before `stop()`; pinned dependencies
  (`constraints.txt`) and LibreChat image digest; ignore rules for session state and
  experiment data; escaped JSON in the hub page; tap refuses non-loopback binds; MCP
  defaults to the workspace; docs corrected. 28 new tests.
- `CURRENT-STATE.md`, `TASK-QUEUE.md`, `DECISIONS.md` (D11–D15), `ROADMAP.md`,
  `DEVELOPMENT.md` (platform rules), `PROJECT-MAP.md`, `AGENTS.md`, this file.
- Outside the repo: the 0.2 harness (`experiments/02-three-way/`) with three
  scenarios, a measuring tap and a browser timer; the architecture reconciliation.

## Verified

```
Windows:
python -m pytest -q                 -> 102 passed, 4 skipped in 8.3s
git ls-files -s                     -> unchanged index; worktree edits are the H1 fix,
                                       the remediation and the docs
```

Linux (before the remediation): 56 passed, 2 skipped, plus 17/17 runtime checks. The
Linux suite needs one re-run after this change; the new tests are platform-independent.

Runtime detail from T-1.4: `launch(wait=False)` → pid+pgid equal, two children in the
group; first `stop()` in 0.20 s with the whole group gone; second `stop()` returns
`stopped: false`; external `SIGKILL` detected and pruned; no leftovers.

## Not verified

- Scenario C of 0.2 (LibreChat as a client): Docker is not installed on the rig and
  installing it is not approved — T-1.7 first.
- End-to-end model streaming from this tree — T-1.1, may be closed by T-1.5 if scenario B passes.
- systemd units, MCP over `npx`, Windows `shell` tool.

## Next step

T-1.7: write the Docker readiness analysis (network/ufw behaviour, GPU isolation, ports,
persistence, rollback) and bring it for a separate decision. Only after approval — install
and run scenario C, then decide the UI question on numbers. In parallel, T-1.6 (MCP
stdio vs HTTP) is unblocked and needs no containers.

## Traps already hit

| Symptom | Cause | How not to repeat |
|---|---|---|
| Windows process dies when "checked" | `os.kill(pid, 0)` is `TerminateProcess` on Windows | use `registry._alive()` |
| `AttributeError: killpg` on Windows | POSIX-only API used unconditionally | use `registry._terminate()` |
| `stop()` hangs ~15 s, then reports success | the child is a zombie (`kill(pid,0)` still succeeds) | `_proc_state()` treats `Z` as dead; `_reap()` after termination |
| `running()` keeps a record of a dead model | liveness said "alive" because the pid lingered as a zombie | same fix; the record is pruned by `_prune()` |
| `pytest` prints no summary | `-q` in CLI plus `addopts = -q` = `-qq` | run `python -m pytest -q` with no `addopts` |
| `git status` shows `AM` on a staged file | working-tree edit on purpose, index kept | expected while the snapshot is frozen; do not `git add` |
