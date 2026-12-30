"""Tests for Roadmap v2 Stage 5: security headers, WCAG 2.2 AA, motion polish, deps, and lean cleanup."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent


def test_agent_and_hub_security_headers_and_no_store(monkeypatch, tmp_path):
    from agent import app as agent_app
    from agent import store as agent_store
    import hub.app as hub_app

    monkeypatch.setattr(agent_store, "DB", tmp_path / "agent.sqlite")
    monkeypatch.setattr(agent_store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(hub_app, "DB", tmp_path / "hub.sqlite")
    monkeypatch.setattr(hub_app, "_INITIALIZED_DBS", set())

    with TestClient(agent_app.app) as acli:
        r_api = acli.get("/api/auth/me")
        assert r_api.headers.get("x-frame-options") == "SAMEORIGIN"
        assert "frame-ancestors 'self'" in r_api.headers.get("content-security-policy", "")
        assert r_api.headers.get("x-content-type-options") == "nosniff"
        assert r_api.headers.get("referrer-policy") == "same-origin"
        assert "camera=()" in r_api.headers.get("permissions-policy", "")
        assert "microphone=(self)" in r_api.headers.get("permissions-policy", "")
        assert r_api.headers.get("cache-control") == "no-store"

    with TestClient(hub_app.app) as hcli:
        r_hub = hcli.get("/healthz")
        assert r_hub.status_code == 200
        assert r_hub.headers.get("x-frame-options") == "SAMEORIGIN"
        assert "frame-ancestors 'self'" in r_hub.headers.get("content-security-policy", "")
        assert r_hub.headers.get("x-content-type-options") == "nosniff"
        assert r_hub.headers.get("referrer-policy") == "same-origin"
        assert "camera=()" in r_hub.headers.get("permissions-policy", "")

        r_hub_api = hcli.get("/api/state")
        assert r_hub_api.headers.get("cache-control") == "no-store"


def test_web_security_headers_proxy_timeout_and_grafana_sandbox():
    next_cfg = (ROOT / "web" / "next.config.ts").read_text(encoding="utf-8")
    for header in ("X-Frame-Options", "Content-Security-Policy", "X-Content-Type-Options", "Referrer-Policy", "Permissions-Policy"):
        assert header in next_cfg

    proxy_src = (ROOT / "web" / "src" / "lib" / "proxy.ts").read_text(encoding="utf-8")
    assert "600_000" in proxy_src
    assert "headersTimeout" in proxy_src
    assert '"permissions-policy"' in proxy_src

    tv_src = (ROOT / "web" / "src" / "components" / "TelemetryView.tsx").read_text(encoding="utf-8")
    assert 'sandbox="allow-scripts allow-same-origin allow-forms"' in tv_src
    assert 'referrerPolicy="same-origin"' in tv_src

    env_ex = (ROOT / "config" / "miyori" / "miyori.env.example").read_text(encoding="utf-8")
    assert "MIYORI_GW_TRUST_PROXY=" in env_ex
    assert "MIYORI_TRUST_PROXY=" in env_ex


def test_wcag22_aa_and_motion_polish_contracts():
    css = (ROOT / "web" / "src" / "app" / "globals.css").read_text(encoding="utf-8")
    assert "--warn: #8f5608;" in css
    assert "--on-accent: #121011;" in css
    assert "--ease-out: cubic-bezier(0.23, 1, 0.32, 1);" in css
    assert "--ease-in-out: cubic-bezier(0.77, 0, 0.175, 1);" in css
    assert "miyoriBlockReveal" not in css
    assert "background-position: 120%" not in css
    assert "@keyframes miyoriShimmer" in css and "opacity: 0.62;" in css
    assert "0.01ms !important" not in css

    rudex = (ROOT / "web" / "src" / "lib" / "rudex-themes.ts").read_text(encoding="utf-8")
    assert '"#8f5608"' in rudex
    assert '"#a66914"' not in rudex

    ui_html = (ROOT / "agent" / "ui.html").read_text(encoding="utf-8")
    assert '<html lang="en">' in ui_html
    assert 'href="#main-content"' in ui_html
    assert "createElement('button')" in ui_html
    assert "prefers-reduced-motion" in ui_html

    hub_css = (ROOT / "hub" / "style.css").read_text(encoding="utf-8")
    assert "scroll-padding-top:" in hub_css
    assert ":focus-visible" in hub_css
    assert "@media (hover:hover) and (pointer:fine)" in hub_css
    assert "@media (prefers-reduced-motion:reduce)" in hub_css
    assert "minmax(min(100%," in hub_css

    shell_src = (ROOT / "web" / "src" / "components" / "AppShell.tsx").read_text(encoding="utf-8")
    assert 'href="#main-content"' in shell_src
    assert "isComposing" in shell_src
    assert "lg:group-focus-within:flex" in shell_src
    assert "useFocusTrap(mobileDrawerRef" in shell_src

    drawer_src = (ROOT / "web" / "src" / "components" / "ArtifactDrawer.tsx").read_text(encoding="utf-8")
    assert "useFocusTrap(asideRef" in drawer_src
    assert "aria-valuenow={drawerWidth}" in drawer_src
    assert "cycleDrawerPreset" in drawer_src

    hud_src = (ROOT / "web" / "src" / "components" / "TelemetryHud.tsx").read_text(encoding="utf-8")
    assert "cycleFloatingCorner" in hud_src
    assert "handleDragKeyDown" in hud_src


def test_deps_docker_gitguardian_and_lean_cleanup():
    # agent/mcp.py must have no UTF-8 BOM and no dead _parse_sse_result
    mcp_raw = (ROOT / "agent" / "mcp.py").read_bytes()
    assert not mcp_raw.startswith(b"\xef\xbb\xbf"), "agent/mcp.py must not start with UTF-8 BOM"
    from agent import ctx_index, mcp, observability, store

    assert not hasattr(mcp.McpServer, "_parse_sse_result")
    assert not hasattr(ctx_index, "chunk_text")
    assert not hasattr(store._PooledConn, "real_close")
    # current_trace_id is used by agent/mcp.py (1122fbd) and must remain intact
    assert hasattr(observability, "current_trace_id")

    # .gitguardian.yaml
    gg = (ROOT / ".gitguardian.yaml").read_text(encoding="utf-8")
    assert "tests/**" in gg

    # Docker compose resource limits and healthchecks
    compose = (ROOT / "config" / "mcp" / "docker-compose.yml").read_text(encoding="utf-8")
    assert compose.count("mem_limit:") >= 7
    assert compose.count("pids_limit:") >= 7
    assert compose.count("healthcheck:") >= 6

    # PostCSS override >= 8.5.23 in web/package.json and lockfile
    pkg = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    assert pkg.get("overrides", {}).get("postcss") == "^8.5.23"
    postcss_pkg = ROOT / "web" / "node_modules" / "postcss" / "package.json"
    if postcss_pkg.is_file():
        ver = json.loads(postcss_pkg.read_text(encoding="utf-8"))["version"]
        parts = tuple(int(x) for x in ver.split(".")[:3])
        assert parts >= (8, 5, 23), f"expected postcss >= 8.5.23, got {ver}"
