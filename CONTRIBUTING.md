# CONTRIBUTING.md

## Before you start

- Bug fix: open an issue with the reproduction (command, expected, actual).
- Feature: describe the use case first. Miyori is deliberately small; a feature that
  needs a new process, a new port or a new dependency needs a reason.
- Read `ARCHITECTURE.md` and `DECISIONS.md` — a change that contradicts an ADR will be
  sent back with "write the ADR first".

## Workflow

```bash
git checkout -b fix/short-description
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m pytest -q
```

1. One logical change per commit. Message: `area: what changed`, imperative.
2. Tests for behaviour, not for coverage numbers.
3. Update documentation in the same commit when behaviour or configuration changes:
   `README.md`, `ARCHITECTURE.md`, `CURRENT-STATE.md`, `TASK-QUEUE.md`.
4. No secrets, no real hostnames, no personal data in tests or examples.

## What gets rejected

- A second proxy on the direct path without a measurement.
- A silent fallback where an error is expected.
- Truncating a prompt instead of rejecting an oversized request.
- New dependency without a one-line justification.
- Reformatting unrelated files.
- "Works on my machine" without the command and output in the PR description.

## Reporting a security issue

Do not open a public issue. See [SECURITY.md](../SECURITY.md).
