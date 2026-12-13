# HANDOFF

Living handoff, not an archive. Overwritten at the end of each session.

Updated: **2026-12-14**, Windows bench (`D:\Programming\Miyori`, `sayomiyori/Miyori` branch `main`).

## Done in this session (Overnight Audit, Hardening, UI/UX & SEO)

- **Backend, Sidecar & Platform Hardening:**
  - `config/mcp/miyori_mcp/*`: `MCP_HOST` binding, `shell=False` argv metacharacter gate (`shell_srv.py`), workflow/OData key traversal sanitization (`comfy_srv.py`, `onec_srv.py`), `doc_write` extension check + HTML escaping (`docs_srv.py`), and `output_subdir` validation for tenant-safe `gen_video` mirroring.
  - `agent/security.py`, `agent/app.py`, `agent/core.py`, `agent/mcp.py`, `agent/ctx_index.py`, `agent/tools.py`, `agent/providers.py`: added sliding-window `AuthRateLimiter` with sanitized loopback `X-Forwarded-For` support; enforced admin RBAC on global skills, providers, orchestrator, model mutations (`POST /api/models/context/*/fits` exact-path exemption), and remote SSH projects; isolated member filesystem paths, compaction memories, inline MCP images, and `gen_video` artifacts under `users/<owner>/`; re-hydrated persisted user images in `/api/chat`; hardened `api_media_file` extensions + `nosniff`.
  - `models/registry.py`, `gateway/gateway.py`, `hub/app.py`, `hub/model_tests.py`, `traceproxy/`, `bin/`: atomic temp writes, local proxy bypass, child cleanup on launch timeout, non-hanging HTTP `gateway` drain + `X-Forwarded-For` rewriting, `HUB_SCHEMA_VERSION = 1` (`PRAGMA user_version`), strict `404`/`502` in `traceproxy`, and CLI exit-code/flag fixes.
- **Frontend UI/UX, `T-3.2` MCP Health UI & `DESIGN.md`:**
  - Wired `T-3.2` MCP Health (`Probe`, admin `Reset`, redacted `Call log`) in `SettingsDialog.tsx`; fixed infinite `GET /api/providers` loop in `SettingsDialog.tsx`; aligned frontend RBAC gating in `AppShell.tsx`, `SettingsDialog.tsx`, and `ModelsView.tsx`; updated `agent/ui.html` (turn cancel, `compacted` banner, inline approval actions).
  - Authored `DESIGN.md` and ran `unslop-anything` accessibility/polish pass (`0` noticeable findings across `web/src` and `agent/ui.html`).
- **Adversarial Review & Critic + SEO:**
  - Ran `Adversarial Reviewer` + `Adversarial Critic`; resolved all 7 findings (`F-1`..`F-7`) and 3 missed tenant/UI issues with new regression tests in `tests/test_mcp_sidecars_security.py`, `tests/test_platform_services_audit.py`, and `tests/test_agent_hardening_and_rbacs.py`.
  - Updated `assets/hero-banner.svg`, `assets/dashboard/badge-{tests,vision,decode}.svg`, `pyproject.toml`, documentation, and GitHub repo metadata (`sayomiyori/Miyori` description + 20 discovery topics).

## Verified

```
Windows (D:\Programming\Miyori, Python 3.14.0, 2026-12-14):
.\.venv\Scripts\python.exe -m pytest -q                                -> 204 passed, 4 skipped
.\.venv\Scripts\python.exe -m compileall -q agent gateway models hub traceproxy bin config/mcp/miyori_mcp -> exit 0
cd web && npx tsc --noEmit --incremental false                         -> exit 0
node .../unslop-anything/scripts/detect.js web\src                     -> 0 noticeable (11 minor)
```

## Not verified

- Physical box reboot recovery (`T-1.2` tail, deferred to maintenance window).
- Maintainer host ops (`O-1`..`O-3`), Temporal (`Phase 2`), ToolHive (`Phase 3`), OTel/Grafana/Langfuse (`T-4.1`), review lane live endpoint (`T-3.6`), and `T-5.1` device agents.

## Next step

1. **`T-3.6`** (configure live `qwen4-review` endpoint in `providers.json` on `hardpro-llm`) or **`T-4.1`** (OTel/structured turn logs + Grafana/Langfuse) + maintainer ops **`O-1..O-3`**.

## Two machines

One branch `main`, `pull.rebase` and `rebase.autoStash` on; see `DEVELOPMENT.md` ("Two machines").
