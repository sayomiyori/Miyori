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
