"""Stage 2 backend security tests: gateway framing, rate limiter, passwords, SSRF, and secret redaction."""
from __future__ import annotations

import asyncio
import importlib
from pathlib import Path

from fastapi.testclient import TestClient
import pytest


def test_gateway_blocks_bare_lf_cl_te_and_fake_ws_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    from gateway import gateway

    # Bare LF header smuggling rejected
    assert gateway.rewrite(b"GET /agent/ping HTTP/1.1\r\nHost: x\nX-Forwarded-For: 1.2.3.4\r\n\r\n") is None
    # Obs-fold / whitespace before colon rejected
    assert gateway.rewrite(b"GET /agent/ping HTTP/1.1\r\nHost : x\r\n\r\n") is None
    # Conflicting Content-Length + Transfer-Encoding rejected
    assert gateway.rewrite(
        b"POST /agent/api/auth/login HTTP/1.1\r\nHost: x\r\nContent-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\n"
    ) is None
    # Non-GET Upgrade: websocket does not bypass Connection: close
    post_ws = gateway.rewrite(b"POST /agent/ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n\r\n")
    assert post_ws is not None and b"Connection: close" in post_ws[0]

    # TRUST_PROXY preserves rightmost valid XFF and X-Forwarded-Proto only from loopback peer
    monkeypatch.setattr(gateway, "TRUST_PROXY", True)
    req = (
        b"GET /agent/api/auth/me HTTP/1.1\r\nHost: studio.hard-pro.ru\r\n"
        b"X-Forwarded-For: 1.1.1.1, 203.0.113.77\r\nX-Forwarded-Proto: https\r\n\r\n"
    )
    rew, _ = gateway.rewrite(req, client_ip="127.0.0.1")
    assert b"X-Forwarded-For: 203.0.113.77" in rew
    assert b"X-Forwarded-Proto: https" in rew

    rew_non_lb, _ = gateway.rewrite(req, client_ip="198.51.100.9")
    assert b"X-Forwarded-For: 198.51.100.9" in rew_non_lb
    assert b"X-Forwarded-Proto: https" not in rew_non_lb

    # Live fake Upgrade: websocket on a 200 OK upstream must NOT pipeline a second request
    async def _scenario() -> None:
        seen_requests: list[bytes] = []

        async def fake_upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            while True:
                try:
                    hdr = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=0.5)
                except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError):
                    break
                seen_requests.append(hdr)
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: keep-alive\r\n\r\nok")
                await writer.drain()
            writer.close()

        up_srv = await asyncio.start_server(fake_upstream, "127.0.0.1", 0)
        up_port = up_srv.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, "AGENT", ("127.0.0.1", up_port))
        monkeypatch.setattr(gateway, "ROUTES", (("/agent", ("127.0.0.1", up_port)),))

        gw_srv = await asyncio.start_server(gateway.handle, "127.0.0.1", 0)
        gw_port = gw_srv.sockets[0].getsockname()[1]
        try:
            r, w = await asyncio.open_connection("127.0.0.1", gw_port)
            # Send fake Upgrade: websocket followed immediately by pipelined second request with spoofed XFF
            w.write(
                b"GET /agent/healthz HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: keep-alive\r\n\r\n"
                b"GET /agent/smuggled HTTP/1.1\r\nHost: x\r\nX-Forwarded-For: 9.9.9.9\r\n\r\n"
            )
            await w.drain()
            resp = await asyncio.wait_for(r.read(), timeout=3.0)
            w.close()
            assert resp.startswith(b"HTTP/1.1 200 OK")
            assert b"Connection: close" in resp
            assert len(seen_requests) == 1
            assert b"/smuggled" not in seen_requests[0]
        finally:
            gw_srv.close()
            await gw_srv.wait_closed()
            up_srv.close()
            await up_srv.wait_closed()

    asyncio.run(_scenario())


def test_agent_security_headers_and_secure_cookie_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "StrongAdminPass!2026")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))

    from agent import app as agent_app, core, security, store

    for mod in (store, security, core, agent_app):
        importlib.reload(mod)
    core._mcp_ready = True
    core._mcp_servers = []

    with TestClient(agent_app.app) as cli:
        r_login = cli.post(
            "/api/auth/login",
            headers={"X-Miyori-Request": "1", "X-Forwarded-Proto": "https"},
            json={"username": "admin", "password": "StrongAdminPass!2026"},
        )
        assert r_login.status_code == 200
        cookie_hdr = r_login.headers.get("set-cookie", "").lower()
        assert "httponly" in cookie_hdr and "secure" in cookie_hdr
        assert r_login.headers.get("x-content-type-options") == "nosniff"
        assert r_login.headers.get("referrer-policy") == "same-origin"
        assert r_login.headers.get("x-frame-options") == "SAMEORIGIN"


def test_rate_limiter_rightmost_xff_bounded_buckets_and_global_user_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from fastapi import HTTPException
    from agent import security

    monkeypatch.setenv("MIYORI_AUTH_MAX_FAILURES", "2")
    monkeypatch.setenv("MIYORI_AUTH_WINDOW_S", "60")
    limiter = security.AuthRateLimiter()

    def _req(xff: str) -> SimpleNamespace:
        return SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={"x-forwarded-for": xff},
        )

    # Rightmost XFF wins over attacker-prepended spoofed IPs
    assert security._client_ip(_req("10.0.0.1, 203.0.113.50")) == "203.0.113.50"

    # Global per-username bucket triggers even when source IP rotates across every attempt
    for i in range(8):
        limiter.record_failure(_req(f"198.51.100.{i + 1}"), "victim")
    with pytest.raises(HTTPException) as exc:
        limiter.check(_req("198.51.100.200"), "victim")
    assert exc.value.status_code == 429

    # FIFO cap bounds _buckets memory under high-cardinality floods
    limiter.MAX_BUCKETS = 32
    for i in range(60):
        limiter.record_failure(_req(f"192.0.2.{(i % 250) + 1}"), f"u{i}")
    assert len(limiter._buckets) <= 35


def test_password_rotation_revokes_sessions_blocks_old_env_pass_and_rate_limits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "EnvBootstrapPass!1")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    monkeypatch.setenv("MIYORI_AUTH_MAX_FAILURES", "3")

    from agent import app as agent_app, core, security, store

    for mod in (store, security, core, agent_app):
        importlib.reload(mod)
    core._mcp_ready = True
    core._mcp_servers = []
    hdr = {"X-Miyori-Request": "1"}

    # Bootstrap admin saves prefs (inserts row with empty pass_hash), then rotates password in DB
    store.set_user_prefs("admin", {"lang": "ru"}, role_hint="admin")
    assert store.update_user_password("admin", "NewAdminPass!2026") is True
    # Old env MIYORI_PASS must no longer authenticate once DB hash exists
    assert store.verify_user_credentials("admin", "EnvBootstrapPass!1", admin_user="admin", admin_pass="EnvBootstrapPass!1") is None
    assert store.verify_user_credentials("admin", "NewAdminPass!2026", admin_user="admin", admin_pass="EnvBootstrapPass!1") is not None

    # Create user, issue two session cookies, rotate password -> old stolen cookie is revoked
    store.create_user("carol", "CarolOldPass!1", role="member")
    stolen_tok = store.issue_auth_token("carol")
    assert store.resolve_auth_token(stolen_tok) == "carol"

    with TestClient(agent_app.app) as cli:
        # Short HTTP password rejected
        r_short = cli.post(
            "/api/users",
            auth=("admin", "NewAdminPass!2026"),
            headers=hdr,
            json={"username": "shorty", "password": "1234567"},
        )
        assert r_short.status_code == 400

        # Login carol via cookie, rotate password -> stolen_tok revoked, caller stays authenticated
        r_in = cli.post("/api/auth/login", headers=hdr, json={"username": "carol", "password": "CarolOldPass!1"})
        assert r_in.status_code == 200
        r_pw = cli.post(
            "/api/auth/password",
            headers=hdr,
            json={"current_password": "CarolOldPass!1", "new_password": "CarolNewPass!2026"},
        )
        assert r_pw.status_code == 200
        assert store.resolve_auth_token(stolen_tok) is None
        assert cli.get("/api/auth/me").status_code == 200

        # Rate limiting on /api/auth/password
        for _ in range(3):
            r_bad = cli.post(
                "/api/auth/password",
                headers=hdr,
                json={"current_password": "wrong-password", "new_password": "AnotherNew!2026"},
            )
            assert r_bad.status_code == 400
        r_lim = cli.post(
            "/api/auth/password",
            headers=hdr,
            json={"current_password": "wrong-password", "new_password": "AnotherNew!2026"},
        )
        assert r_lim.status_code == 429

