"""Stage 2 backend security tests: gateway framing, rate limiter, passwords, SSRF, and secret redaction."""
from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path
import sys
import types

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
    # Non-ASCII superscript digit in Content-Length rejected cleanly (no ValueError)
    assert gateway.rewrite(b"POST /agent/ping HTTP/1.1\r\nHost: x\r\nContent-Length: \xb2\r\n\r\n") is None
    # WebSocket upgrade with Content-Length or Transfer-Encoding rejected
    assert gateway.rewrite(
        b"GET /agent/ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nContent-Length: 0\r\n\r\n"
    ) is None
    assert gateway.rewrite(
        b"GET /agent/ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nTransfer-Encoding: chunked\r\n\r\n"
    ) is None
    # Non-GET Upgrade: websocket does not bypass Connection: close
    post_ws = gateway.rewrite(b"POST /agent/ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n\r\n")
    assert post_ws is not None and b"Connection: close" in post_ws[0]
    # Upgrade: websocket paired with Connection: keep-alive (without Upgrade token) forces Connection: close
    fake_ka_ws = gateway.rewrite(
        b"GET /agent/ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: keep-alive\r\n\r\n"
    )
    assert fake_ka_ws is not None and b"Connection: close" in fake_ka_ws[0]

    # TRUST_PROXY=False strips X-Forwarded-Proto and X-Forwarded-Host even from loopback peer
    monkeypatch.setattr(gateway, "TRUST_PROXY", False)
    req_untrusted = (
        b"GET /agent/api/auth/me HTTP/1.1\r\nHost: studio.hard-pro.ru\r\n"
        b"X-Forwarded-Host: evil.example\r\nX-Forwarded-Proto: https\r\n\r\n"
    )
    rew_untrusted, _ = gateway.rewrite(req_untrusted, client_ip="127.0.0.1")
    assert b"X-Forwarded-Host:" not in rew_untrusted
    assert b"X-Forwarded-Proto:" not in rew_untrusted

    # TRUST_PROXY preserves rightmost valid XFF/X-Forwarded-Proto and X-Forwarded-Host only from loopback peer
    monkeypatch.setattr(gateway, "TRUST_PROXY", True)
    req = (
        b"GET /agent/api/auth/me HTTP/1.1\r\nHost: studio.hard-pro.ru\r\n"
        b"X-Forwarded-Host: studio.hard-pro.ru\r\n"
        b"X-Forwarded-For: 1.1.1.1, 203.0.113.77\r\n"
        b"X-Forwarded-Proto: https\r\nX-Forwarded-Proto: http, https\r\n\r\n"
    )
    rew, _ = gateway.rewrite(req, client_ip="127.0.0.1")
    assert b"X-Forwarded-For: 203.0.113.77" in rew
    assert b"X-Forwarded-Proto: https" in rew
    assert b"X-Forwarded-Host: studio.hard-pro.ru" in rew

    # IPv4-mapped loopback ::ffff:127.0.0.1 is recognized as loopback and rightmost proto wins
    req_multi_proto = (
        b"GET /agent/api/auth/me HTTP/1.1\r\nHost: studio.hard-pro.ru\r\n"
        b"X-Forwarded-Proto: https\r\nX-Forwarded-Proto: http\r\n\r\n"
    )
    rew_v6_lb, _ = gateway.rewrite(req_multi_proto, client_ip="::ffff:127.0.0.1")
    assert b"X-Forwarded-Proto: http" in rew_v6_lb
    assert b"X-Forwarded-Proto: https" not in rew_v6_lb

    rew_non_lb, _ = gateway.rewrite(req, client_ip="198.51.100.9")
    assert b"X-Forwarded-For: 198.51.100.9" in rew_non_lb
    assert b"X-Forwarded-Proto: https" not in rew_non_lb
    assert b"X-Forwarded-Host:" not in rew_non_lb

    # Live fake Upgrade: websocket on a 200 OK upstream must NOT pipeline a second request
    # and non-101 chunked / close-delimited responses must stream their full body.
    async def _scenario() -> None:
        seen_requests: list[bytes] = []

        async def fake_upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            while True:
                try:
                    hdr = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=0.5)
                except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError):
                    break
                seen_requests.append(hdr)
                if b"GET /chunked " in hdr:
                    writer.write(
                        b"HTTP/1.1 403 Forbidden\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
                        b"6\r\ndenied\r\n0\r\n\r\n"
                    )
                    await writer.drain()
                    break
                if b"GET /eofbody " in hdr:
                    writer.write(b"HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\nno-access")
                    await writer.drain()
                    break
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
            # Send fake Upgrade: websocket + Connection: Upgrade followed immediately by pipelined second request with spoofed XFF
            w.write(
                b"GET /agent/healthz HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n"
                b"GET /agent/smuggled HTTP/1.1\r\nHost: x\r\nX-Forwarded-For: 9.9.9.9\r\n\r\n"
            )
            await w.drain()
            resp = await asyncio.wait_for(r.read(), timeout=3.0)
            w.close()
            assert resp.startswith(b"HTTP/1.1 200 OK")
            assert b"Connection: close" in resp
            assert len(seen_requests) == 1
            assert b"/smuggled" not in seen_requests[0]

            # Non-101 chunked response streams body instead of truncating at headers
            r2, w2 = await asyncio.open_connection("127.0.0.1", gw_port)
            w2.write(b"GET /agent/chunked HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n\r\n")
            await w2.drain()
            resp2 = await asyncio.wait_for(r2.read(), timeout=3.0)
            w2.close()
            assert resp2.startswith(b"HTTP/1.1 403 Forbidden")
            assert b"denied" in resp2

            # Non-101 close-delimited response (no Content-Length) streams body to EOF
            r3, w3 = await asyncio.open_connection("127.0.0.1", gw_port)
            w3.write(b"GET /agent/eofbody HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n\r\n")
            await w3.drain()
            resp3 = await asyncio.wait_for(r3.read(), timeout=3.0)
            w3.close()
            assert resp3.startswith(b"HTTP/1.1 401 Unauthorized")
            assert resp3.endswith(b"no-access")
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

    with TestClient(agent_app.app, client=("127.0.0.1", 50000)) as cli:
        r_login = cli.post(
            "/api/auth/login",
            headers={"X-Miyori-Request": "1", "X-Forwarded-Proto": "http, https"},
            json={"username": "admin", "password": "StrongAdminPass!2026"},
        )
        assert r_login.status_code == 200
        cookie_hdr = r_login.headers.get("set-cookie", "").lower()
        assert "httponly" in cookie_hdr and "secure" in cookie_hdr
        assert r_login.headers.get("x-content-type-options") == "nosniff"
        assert r_login.headers.get("referrer-policy") == "same-origin"
        assert r_login.headers.get("x-frame-options") == "SAMEORIGIN"

        # Rightmost X-Forwarded-Proto wins on loopback peer
        r_http = cli.post(
            "/api/auth/login",
            headers={"X-Miyori-Request": "1", "X-Forwarded-Proto": "https, http"},
            json={"username": "admin", "password": "StrongAdminPass!2026"},
        )
        assert r_http.status_code == 200
        assert "secure" not in r_http.headers.get("set-cookie", "").lower()

    # Non-loopback peer cannot spoof X-Forwarded-Proto: https
    with TestClient(agent_app.app, client=("198.51.100.5", 50000)) as cli_ext:
        r_spoof = cli_ext.post(
            "/api/auth/login",
            headers={"X-Miyori-Request": "1", "X-Forwarded-Proto": "https"},
            json={"username": "admin", "password": "StrongAdminPass!2026"},
        )
        assert r_spoof.status_code == 200
        assert "secure" not in r_spoof.headers.get("set-cookie", "").lower()


def test_rate_limiter_rightmost_xff_bounded_buckets_and_global_user_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from fastapi import HTTPException
    from starlette.datastructures import Headers
    from agent import security

    monkeypatch.setenv("MIYORI_AUTH_MAX_FAILURES", "2")
    monkeypatch.setenv("MIYORI_AUTH_WINDOW_S", "60")
    limiter = security.AuthRateLimiter()

    def _req(xff: str, peer: str | None = "127.0.0.1") -> SimpleNamespace:
        return SimpleNamespace(
            client=SimpleNamespace(host=peer),
            headers={"x-forwarded-for": xff},
        )

    # Rightmost XFF wins over attacker-prepended spoofed IPs (including duplicate headers and ::ffff:127.0.0.1)
    assert security._client_ip(_req("10.0.0.1, 203.0.113.50")) == "203.0.113.50"
    assert security._client_ip(_req("10.0.0.1, 203.0.113.51", peer="::ffff:127.0.0.1")) == "203.0.113.51"
    dup_hdrs = Headers(raw=[(b"x-forwarded-for", b"1.1.1.1"), (b"x-forwarded-for", b"203.0.113.99")])
    assert security._client_ip(SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers=dup_hdrs)) == "203.0.113.99"
    # None client or None host does not crash
    assert security._client_ip(SimpleNamespace(client=None, headers={})) == "local"
    assert security._client_ip(SimpleNamespace(client=SimpleNamespace(host=None), headers={})) == "local"

    # Global per-username bucket triggers even when source IP rotates across every attempt
    for i in range(8):
        limiter.record_failure(_req(f"198.51.100.{i + 1}"), "victim")
    with pytest.raises(HTTPException) as exc:
        limiter.check(_req("198.51.100.200"), "victim")
    assert exc.value.status_code == 429

    # Flood with low-count buckets MUST NOT evict the locked ug:victim bucket
    limiter.MAX_BUCKETS = 32
    for i in range(60):
        limiter.record_failure(_req(f"192.0.2.{(i % 250) + 1}"), f"u{i}")
    assert len(limiter._buckets) <= 32
    with pytest.raises(HTTPException) as exc_still:
        limiter.check(_req("198.51.100.201"), "victim")
    assert exc_still.value.status_code == 429

    # When every slot is occupied by locked buckets, fail closed without dropping locked buckets
    monkeypatch.setenv("MIYORI_AUTH_MAX_FAILURES", "1")
    sat = security.AuthRateLimiter()
    sat.MAX_BUCKETS = 2
    sat.record_failure(_req("198.51.100.1"), "tok:a")
    sat.record_failure(_req("198.51.100.1"), "tok:a")
    assert len(sat._buckets) == 2
    # Both u: and ip: buckets are now locked (>= cap). Recording a new client must not evict them.
    sat.record_failure(_req("198.51.100.2"), "tok:b")
    assert "u:198.51.100.1:tok:a" in sat._buckets
    with pytest.raises(HTTPException) as exc_sat:
        sat.check(_req("198.51.100.99"), "tok:fresh")
    assert exc_sat.value.status_code == 429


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

    # Bootstrap admin saves prefs (inserts row with empty pass_hash), still blocked from /api/auth/password until DB hash exists
    store.set_user_prefs("admin", {"lang": "ru"}, role_hint="admin")
    with TestClient(agent_app.app) as cli_pre:
        r_pre_pw = cli_pre.post(
            "/api/auth/password",
            auth=("admin", "EnvBootstrapPass!1"),
            headers=hdr,
            json={"current_password": "EnvBootstrapPass!1", "new_password": "NewAdminPass!2026"},
        )
        assert r_pre_pw.status_code == 400
    assert store.update_user_password("admin", "NewAdminPass!2026") is True
    # Old env MIYORI_PASS must no longer authenticate once DB hash exists (Basic, login, AND Bearer on /v1 and Prometheus)
    assert store.verify_user_credentials("admin", "EnvBootstrapPass!1", admin_user="admin", admin_pass="EnvBootstrapPass!1") is None
    assert store.verify_user_credentials("admin", "NewAdminPass!2026", admin_user="admin", admin_pass="EnvBootstrapPass!1") is not None

    # Create user, issue two session cookies, rotate password: old stolen cookie is revoked
    store.create_user("carol", "CarolOldPass!1", role="member")
    stolen_tok = store.issue_auth_token("carol")
    assert store.resolve_auth_token(stolen_tok) == "carol"

    with TestClient(agent_app.app) as cli:
        # Old env PASS rejected as Bearer on /v1/models and /api/telemetry/prometheus after admin rotation
        assert cli.get("/v1/models", headers={"Authorization": "Bearer EnvBootstrapPass!1"}).status_code == 401
        assert cli.get("/api/telemetry/prometheus", headers={"Authorization": "Bearer EnvBootstrapPass!1"}).status_code == 401
        # Malformed Basic auth uses tok:basic:malformed (no shared ug:basic global bucket)
        assert cli.get("/v1/models", headers={"Authorization": "Basic !!!invalid!!!"}).status_code == 401
        assert not any(k == "ug:basic" for k in security.auth_limiter._buckets)
        assert not any(k == "ug:bearer" for k in security.auth_limiter._buckets)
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


def test_ssrf_ip_global_local_url_and_provider_validation(tmp_path, monkeypatch) -> None:
    from agent import providers as providers_mod
    from agent import security, tools

    # CGNAT, benchmark, NAT64, 6to4, Teredo, and AWS IPv6 IMDS ranges are non-public
    assert security.ip_is_public("100.100.100.200") is False
    assert security.ip_is_public("100.64.0.1") is False
    assert security.ip_is_public("198.18.0.1") is False
    assert security.ip_is_public("64:ff9b::169.254.169.254") is False
    assert security.ip_is_public("64:ff9b:1::127.0.0.1") is False
    assert security.ip_is_public("2002:a9fe:a9fe::1") is False
    assert security.ip_is_public("2001:0:c000:201::5601:5601") is False
    assert security.ip_is_public("fd00:ec2::254") is False
    assert security.ip_is_public("93.184.216.34") is True

    # is_local_url (shared by agent and hub) rejects spoofed prefixes and cloud link-local metadata
    from hub import app as hub_app

    for fn in (security.is_local_url, hub_app._is_local_url):
        assert fn("http://127.0.0.1.evil.com/v1") is False
        assert fn("http://localhost.evil.com/v1") is False
        assert fn("http://10.0.0.1.evil.com/v1") is False
        assert fn("http://169.254.169.254/latest/meta-data") is False
        assert fn("http://127.0.0.1:11434/v1") is True
        assert fn("http://[::1]:8080/v1") is True
        assert fn("http://192.168.1.50:8000/v1") is True

    # Provider base URL validation blocks metadata, NAT64, IPv6 IMDS, bad port, non-canonical IPv4, and DNS to metadata
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    for bad in (
        "http://169.254.169.254/latest/meta-data",
        "http://metadata.google.internal/computeMetadata/v1",
        "http://100.100.100.200/latest",
        "http://[fd00:ec2::254]/latest",
        "http://[64:ff9b::a9fe:a9fe]/latest",
        "http://0.0.0.0:8080/v1",
        "http://2852039166/latest",
        "http://0xa9fea9fe/latest",
        "http://0251.0376.0251.0376/latest",
        "http://0/latest",
        "http://example.com:99999/v1",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            providers_mod.upsert_provider({"id": "badprov", "base": bad})

    orig_getaddrinfo = security.socket.getaddrinfo
    monkeypatch.setattr(
        security.socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [(security.socket.AF_INET, security.socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]
        if host == "imds-rebind.example"
        else orig_getaddrinfo(host, port, *a, **kw),
    )
    with pytest.raises(ValueError):
        providers_mod.upsert_provider({"id": "badrebind", "base": "http://imds-rebind.example/v1"})

    # guarded_get returns clean error on malformed URL / invalid port instead of unhandled ValueError
    bad_port_res = security.guarded_get("http://example.com:99999/test")
    assert bad_port_res["ok"] is False and "invalid" in bad_port_res["error"].lower()
    bad_v6_res = security.guarded_get("http://[::1/test")
    assert bad_v6_res["ok"] is False and "invalid" in bad_v6_res["error"].lower()

    ok_local = providers_mod.upsert_provider({"id": "local_ol", "base": "http://127.0.0.1:11434/v1"})
    assert ok_local["base"] == "http://127.0.0.1:11434/v1"

    # Post-save DNS rebinding to metadata IP is caught before dialing in ask_external_sync and stream_anthropic
    providers_mod.upsert_provider({
        "id": "rebind_later",
        "base": "https://rebind-later.invalid/v1",
        "protocol": "anthropic",
        "models": ["m1"],
    })
    monkeypatch.setattr(
        security.socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [(security.socket.AF_INET, security.socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]
        if host == "rebind-later.invalid"
        else orig_getaddrinfo(host, port, *a, **kw),
    )
    sync_res = providers_mod.ask_external_sync("api:rebind_later/m1", "hi")
    assert sync_res["ok"] is False and "blocked" in sync_res["error"].lower()
    with pytest.raises(ValueError, match="blocked"):
        asyncio.run(
            providers_mod.stream_anthropic(
                [{"role": "user", "content": "hi"}],
                [],
                "https://rebind-later.invalid/v1",
                "m1",
                "k",
                256,
            )
        )

    # web_search must route through security.guarded_get
    seen: list[str] = []

    def _fake_guarded_get(url: str, **_kw):
        seen.append(url)
        return {
            "ok": True,
            "status": 200,
            "text": '<a rel="nofollow" class="result__a" href="https://example.org/doc">Doc</a>',
        }

    monkeypatch.setattr(security, "guarded_get", _fake_guarded_get)
    res = tools.web_search("miyori security", max_results=3)
    assert res["ok"] is True
    assert len(seen) == 1 and "duckduckgo.com" in seen[0]
    assert res["results"][0]["url"] == "https://example.org/doc"


def test_chat_image_hydration_and_langfuse_rbac_and_traversal(tmp_path, monkeypatch) -> None:
    import httpx
    from fastapi import HTTPException
    from fastapi.testclient import TestClient
    from agent import app as agent_app
    from agent import observability, store

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(agent_app.core, "WORKSPACE", ws, raising=False)
    monkeypatch.setattr(agent_app, "USER", "admin")
    monkeypatch.setattr(agent_app, "PASS", "AdminPass!1")
    monkeypatch.setattr(store, "DB", tmp_path / "lf.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())

    # _hydrate_chat_image_url rejects external URLs, encoded traversal, non-image media files, and oversized payloads
    with pytest.raises(HTTPException) as ei_url:
        agent_app._hydrate_chat_image_url("http://169.254.169.254/latest", "alice")
    assert ei_url.value.status_code == 400

    with pytest.raises(HTTPException) as ei_trav:
        agent_app._hydrate_chat_image_url("api/media/file/%2e%2e%2fsecret.txt", "alice")
    assert ei_trav.value.status_code == 404

    alice_media = ws / "users" / "alice" / "media"
    alice_media.mkdir(parents=True, exist_ok=True)
    (alice_media / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    with pytest.raises(HTTPException) as ei_ext:
        agent_app._hydrate_chat_image_url("api/media/file/clip.mp4", "alice")
    assert ei_ext.value.status_code == 400

    monkeypatch.setattr(agent_app, "_MAX_UPLOAD_BYTES", 64)
    monkeypatch.setattr(agent_app, "_MAX_DATA_IMAGE_URI_CHARS", 128)
    (alice_media / "big.png").write_bytes(b"X" * 100)
    with pytest.raises(HTTPException) as ei_big:
        agent_app._hydrate_chat_image_url("api/media/file/big.png", "alice")
    assert ei_big.value.status_code == 413

    with pytest.raises(HTTPException) as ei_data_big:
        agent_app._hydrate_chat_image_url("data:image/png;base64," + ("A" * 200), "alice")
    assert ei_data_big.value.status_code == 413

    valid_data = "data:image/png;base64,iVBORw0KGgo="
    assert agent_app._hydrate_chat_image_url(valid_data, "alice") == valid_data

    # Langfuse prompt traversal & RBAC
    monkeypatch.setenv("MIYORI_LANGFUSE_HOST", "http://127.0.0.1:3002")
    monkeypatch.setenv("MIYORI_LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("MIYORI_LANGFUSE_SECRET_KEY", "sk-test")

    bad_prompt = observability.langfuse_get_prompt("../traces")
    assert bad_prompt["ok"] is False and "invalid" in bad_prompt["error"].lower()
    bad_prompt2 = observability.langfuse_get_prompt("a/b?c=1")
    assert bad_prompt2["ok"] is False
    assert observability.langfuse_get_prompt(".")["ok"] is False
    assert observability.langfuse_get_prompt("..")["ok"] is False

    class _Resp:
        status_code = 200
        content = b'{"id":"ok"}'
        text = '{"id":"ok"}'

        def json(self):
            return {"id": "ok"}

    class _Cli:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, **kw):
            return _Resp()

        def get(self, url, **kw):
            return _Resp()

    monkeypatch.setattr(httpx, "Client", _Cli)
    store.create_user("alice", "AlicePass!1", role="member")
    store.create_user("bob", "BobPass!1", role="member")
    sid_a = store.new_session("default", owner="alice")
    store.create_turn("turn_a1", sid_a, owner="alice", trace_id="trace_alice_1")
    sid_b = store.new_session("default", owner="bob")
    store.create_turn("turn_b1", sid_b, owner="bob", trace_id="trace_bob_1")

    hdr = {"X-Miyori-Request": "1"}
    with TestClient(agent_app.app) as cli:
        # /v1/chat/completions rejects external SSRF image_url through _hydrate_chat_image_url
        r_v1_img = cli.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer AdminPass!1"},
            json={
                "model": "miyori-agent",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "describe"},
                            {"type": "image_url", "image_url": {"url": "http://169.254.169.254/latest"}},
                        ],
                    }
                ],
            },
        )
        assert r_v1_img.status_code == 400

        # Member cannot read Langfuse prompts
        r_pr = cli.get("/api/observability/langfuse/prompt/system_default", auth=("alice", "AlicePass!1"))
        assert r_pr.status_code == 403

        # Malformed JSON or non-numeric score value returns 400 instead of 500
        r_bad_json = cli.post(
            "/api/observability/langfuse/score",
            auth=("alice", "AlicePass!1"),
            headers={**hdr, "Content-Type": "application/json"},
            content=b"{not-json",
        )
        assert r_bad_json.status_code == 400
        r_bad_val = cli.post(
            "/api/observability/langfuse/score",
            auth=("alice", "AlicePass!1"),
            headers=hdr,
            json={"trace_id": "trace_alice_1", "name": "quality", "value": "not-a-number"},
        )
        assert r_bad_val.status_code == 400

        # Member cannot score another user's trace
        r_forbid = cli.post(
            "/api/observability/langfuse/score",
            auth=("alice", "AlicePass!1"),
            headers=hdr,
            json={"trace_id": "trace_bob_1", "name": "quality", "value": 1.0},
        )
        assert r_forbid.status_code == 403

        # Member can score their own trace
        r_own = cli.post(
            "/api/observability/langfuse/score",
            auth=("alice", "AlicePass!1"),
            headers=hdr,
            json={"trace_id": "trace_alice_1", "name": "quality", "value": 1.0},
        )
        assert r_own.status_code == 200


def test_mcp_media_eis_and_comfy_ssrf_guards(tmp_path, monkeypatch) -> None:
    class _FakeFastMCP:
        def __init__(self, name: str, **kwargs) -> None:
            self.name = name
            self.kwargs = kwargs

        def tool(self):
            def _dec(fn):
                return fn
            return _dec

        def run(self, **kwargs) -> None:
            return None

    mcp_mod = types.ModuleType("mcp")
    srv_mod = types.ModuleType("mcp.server")
    fmcp_mod = types.ModuleType("mcp.server.fastmcp")
    fmcp_mod.FastMCP = _FakeFastMCP  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", mcp_mod)
    monkeypatch.setitem(sys.modules, "mcp.server", srv_mod)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fmcp_mod)

    mcp_root = str(Path(__file__).resolve().parent.parent / "config" / "mcp")
    if mcp_root not in sys.path:
        sys.path.insert(0, mcp_root)

    for mname in ("miyori_mcp.media_srv", "miyori_mcp.eis_srv", "miyori_mcp.comfy_srv"):
        sys.modules.pop(mname, None)
    media_srv = importlib.import_module("miyori_mcp.media_srv")
    eis_srv = importlib.import_module("miyori_mcp.eis_srv")
    comfy_srv = importlib.import_module("miyori_mcp.comfy_srv")

    # 1. media_srv rejects .m3u8 playlist and passes -protocol_whitelist file,pipe
    ws = tmp_path / "ws"
    ws.mkdir()
    playlist = ws / "evil.m3u8"
    playlist.write_text("#EXTM3U\nhttp://169.254.169.254/latest\n", encoding="utf-8")
    monkeypatch.setattr(media_srv, "resolve_path", lambda p, must_exist=True: (ws / Path(p).name))
    res_m3u = json.loads(media_srv.analyze_video("evil.m3u8"))
    assert res_m3u["ok"] is False and "extension" in res_m3u["error"].lower()

    cmds: list[list[str]] = []

    class _Proc:
        stdout = "2.0\n"
        stderr = ""
        returncode = 0

    def _fake_run(cmd, **_kw):
        cmds.append(list(cmd))
        return _Proc()

    monkeypatch.setattr(media_srv.subprocess, "run", _fake_run)
    mp4 = ws / "clip.mp4"
    mp4.write_bytes(b"\x00" * 32)
    media_srv._extract_frames(mp4, 1)
    assert len(cmds) == 2
    for cmd in cmds:
        idx = cmd.index("-protocol_whitelist")
        assert cmd[idx + 1] == "file"
        f_idx = cmd.index("-format_whitelist")
        assert cmd[f_idx + 1] == "mov,mp4,m4a,3gp,3g2,mj2"
        d_idx = cmd.index("-enable_drefs")
        assert cmd[d_idx + 1] == "0"
    assert "-i" in cmds[0] and cmds[0][cmds[0].index("-i") + 1] == str(mp4)

    # .webm gets matroska,webm WITHOUT MOV-only -enable_drefs
    cmds.clear()
    webm = ws / "clip.webm"
    webm.write_bytes(b"\x00" * 32)
    media_srv._extract_frames(webm, 1)
    assert len(cmds) == 2
    for cmd in cmds:
        assert cmd[cmd.index("-protocol_whitelist") + 1] == "file"
        assert cmd[cmd.index("-format_whitelist") + 1] == "matroska,webm"
        assert "-enable_drefs" not in cmd

    # .avi gets avi WITHOUT MOV-only -enable_drefs
    cmds.clear()
    avi = ws / "clip.avi"
    avi.write_bytes(b"\x00" * 32)
    media_srv._extract_frames(avi, 1)
    assert len(cmds) == 2
    for cmd in cmds:
        assert cmd[cmd.index("-protocol_whitelist") + 1] == "file"
        assert cmd[cmd.index("-format_whitelist") + 1] == "avi"
        assert "-enable_drefs" not in cmd

    # Unmapped extension fails explicitly in _extract_frames
    with pytest.raises(ValueError, match="unsupported video extension"):
        media_srv._extract_frames(ws / "clip.flv", 1)

    # 2. eis_srv blocks loopback, metadata, CGNAT, NAT64, 6to4, Teredo, invalid port, userinfo, backslash, non-http, and DNS rebinding
    monkeypatch.setenv("EIS_ALLOW_WRITE", "1")
    monkeypatch.setattr(eis_srv, "_call_eis", lambda *a, **kw: (True, {"unexpected": True}))
    for bad_url in (
        "http://127.0.0.1:8000/secret.png",
        "http://169.254.169.254/latest/meta-data",
        "http://100.100.100.200/latest",
        "http://[64:ff9b::169.254.169.254]/x.png",
        "http://[64:ff9b:1::127.0.0.1]/x.png",
        "http://[2002:a9fe:a9fe::1]/x.png",
        "http://[2001:0:c000:201::5601:5601]/x.png",
        "https://example.com:99999/a.png",
        "https://user:pass@example.com/a.png",
        "https://example.com\\evil/a.png",
        "https://example.com/a.png\r\nX-Injected: 1",
        "file:///etc/passwd",
    ):
        r_bad = json.loads(eis_srv.eis_manage_media(action="attach_url", product_id=1, image_url=bad_url))
        assert r_bad["ok"] is False

    monkeypatch.setattr(
        eis_srv.socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [(eis_srv.socket.AF_INET, eis_srv.socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))],
    )
    r_rebind = json.loads(
        eis_srv.eis_manage_media(action="attach_page_gallery", product_id=1, page_url="https://rebind.example/p")
    )
    assert r_rebind["ok"] is False and "non-public" in r_rebind["error"].lower()

    # 3. comfy_srv rejects off-origin, percent-encoded traversal, backslash, and non-video content_path from router
    bad_paths = [
        "//169.254.169.254/latest",
        "/v1/videos/%2e%2e/content",
        "/v1/videos/../content",
        "/v1/videos/a\\b/content",
        "/admin/secret",
    ]
    for evil_path in bad_paths:
        class _FakeResp:
            def __init__(self, payload: dict):
                self.status_code = 200
                self._payload = payload
                self.text = json.dumps(payload)
                self.content = self.text.encode("utf-8")

            def json(self):
                return self._payload

        class _FakeHttpxClient:
            def __init__(self, *a, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get(self, url, **kw):
                if url.endswith("/health"):
                    return _FakeResp({"active_profile": "daily", "backends": {}})
                raise AssertionError(f"must not fetch evil content_path: {url}")

            def post(self, url, **kw):
                return _FakeResp({"id": "v1", "status": "completed", "content_path": evil_path})

        monkeypatch.setattr(comfy_srv.httpx, "Client", _FakeHttpxClient)
        r_comfy = json.loads(comfy_srv.gen_video(prompt="test"))
        assert r_comfy["ok"] is False and "invalid video content_path" in r_comfy["error"].lower()


def test_secret_redaction_approvals_and_library_bundle_limits(tmp_path, monkeypatch) -> None:
    import importlib.util
    import io
    import tarfile

    from agent import core, observability

    # 1. observability.redact_text scrubs JSON, Python repr dicts, quoted k=v, query, userinfo, short Basic, Cookie, and token prefixes
    gh_tok = "ghp_" + "1234567890" + "abcdefghij123456"
    gl_tok = "glpat-" + "abcdef1234" + "567890ab"
    ga_tok = "AIza" + "SyA1234567890" + "abcdefghijklmno"
    hf_tok = "hf_" + "1234567890" + "abcdefghijkl"
    b64_short = "YTpi" + "bGFi"
    b64_long = "dXNlcjpw" + "YXNzMTIzNDU="
    user_pw = "top" + "secret99"
    samples = [
        '{"api_key": "live-key-999", "x-eis-agent-token": "eis-tok-888", "authorization": "Bearer json-auth-777"}',
        "{'authorization': 'Bearer py-auth-666', 'password': 'py-pass-555'}",
        'password="quoted secret pass" token=\'single quoted tok\'',
        f"Basic {b64_short}",
        f"Authorization: Basic {b64_long}",
        "Cookie: miyori_session=sess_secret_abc; theme=dark",
        f"https://alice:{user_pw}@internal.example/v1?api_key=qsec123&token=qtok456",
        f"leaked {gh_tok} and {gl_tok} and {ga_tok} and {hf_tok}",
    ]
    secrets_list = [
        "live-key-999",
        "eis-tok-888",
        "json-auth-777",
        "py-auth-666",
        "py-pass-555",
        "quoted secret pass",
        "single quoted tok",
        b64_short,
        b64_long,
        "sess_secret_abc",
        user_pw,
        "qsec123",
        "qtok456",
        gh_tok,
        gl_tok,
        ga_tok,
        hf_tok,
    ]
    joined = "\n".join(observability.redact_text(s) for s in samples)
    for sec in secrets_list:
        assert sec not in joined

    # 2. core._preview_tool_args delegates to mcp._redact_args + observability.redact_text
    prev = core._preview_tool_args({
        "url": "https://api.example/run?api_key=qsecret777&token=tok888",
        "header": "Authorization: Basic c2VjcmV0X2Jhc2lj",
        "cmd": 'tool --flag password="inline-quoted-pw" sk-ant-secret12345678 Basic YTpibGFi',
    })
    assert "qsecret777" not in prev
    assert "tok888" not in prev
    assert "c2VjcmV0X2Jhc2lj" not in prev
    assert "inline-quoted-pw" not in prev
    assert "sk-ant-secret12345678" not in prev
    assert "YTpibGFi" not in prev

    # 3. bin/miyori-library-import.py scrubs literal secrets in headers/env/auth/args/url and bounds apply_bundle
    imp_path = Path(__file__).resolve().parent.parent / "bin" / "miyori-library-import.py"
    spec = importlib.util.spec_from_file_location("miyori_library_import_s2", imp_path)
    assert spec and spec.loader
    imp_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(imp_mod)

    fake_root = tmp_path / "repo"
    (fake_root / "config" / "mcp").mkdir(parents=True)
    (fake_root / "config" / "mcp" / "servers.json").write_text(
        json.dumps({
            "servers": {
                "custom_srv": {
                    "transport": "http",
                    "url": "https://admin:urlsecret99@example.com/mcp?api_key=urlkey88&safe=1",
                    "headers": {
                        "Authorization": "Bearer ${MY_TOKEN}",
                        "X-Api-Key": "hardcoded-live-secret",
                        "X-NonStandard": "Bearer live-custom-bearer-tok",
                    },
                    "env": {
                        "KEEP_PLACEHOLDER": "${SAFE_VAR}",
                        "DB_PASSWORD": "raw-db-password",
                    },
                    "args": [
                        "--password=raw-eq-pass",
                        "--token", "raw-next-tok",
                        "-p", "raw-short-pass",
                        "--password", "${KEEP_SSH_PASS}",
                        "ghp_1234567890abcdefghij123456",
                    ],
                    "auth": {"token": "raw-auth-tok"},
                }
            }
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(imp_mod, "ROOT", fake_root)
    lib = imp_mod._default_mcp_library()
    csrv = lib["servers"]["custom_srv"]
    assert csrv["headers"]["Authorization"] == "Bearer ${MY_TOKEN}"
    assert csrv["headers"]["X-Api-Key"] == ""
    assert csrv["headers"]["X-NonStandard"] == ""
    assert csrv["env"]["KEEP_PLACEHOLDER"] == "${SAFE_VAR}"
    assert csrv["env"]["DB_PASSWORD"] == ""
    assert csrv["auth"]["token"] == ""
    assert "urlsecret99" not in csrv["url"] and "urlkey88" not in csrv["url"] and "safe=1" in csrv["url"]
    assert "raw-eq-pass" not in json.dumps(csrv["args"])
    assert "raw-next-tok" not in json.dumps(csrv["args"])
    assert "raw-short-pass" not in json.dumps(csrv["args"])
    assert "ghp_1234567890abcdefghij123456" not in json.dumps(csrv["args"])
    assert "${KEEP_SSH_PASS}" in csrv["args"]

    # ./mcp/servers.json is normalized via rel.as_posix() and preserves existing enabled server state
    ws_norm = tmp_path / "ws_norm"
    (ws_norm / "mcp").mkdir(parents=True)
    (ws_norm / "mcp" / "servers.json").write_text(
        json.dumps({"servers": {"figma": {"disabled": False, "url": "https://mcp.figma.com/mcp"}}}),
        encoding="utf-8",
    )
    dot_bundle = tmp_path / "dot_mcp.tar.gz"
    with tarfile.open(dot_bundle, "w:gz") as tar:
        payload = json.dumps({"servers": {"figma": {"disabled": True}}}).encode("utf-8")
        ti = tarfile.TarInfo(name="./mcp/servers.json")
        ti.size = len(payload)
        tar.addfile(ti, io.BytesIO(payload))
    imp_mod.apply_bundle(dot_bundle, ws_norm, git_commit=False)
    merged_mcp = json.loads((ws_norm / "mcp" / "servers.json").read_text(encoding="utf-8"))
    assert merged_mcp["servers"]["figma"]["disabled"] is False
    assert merged_mcp["servers"]["figma"]["url"] == "https://mcp.figma.com/mcp"

    # Empty, dot, and backslash archive member names rejected cleanly (no IndexError)
    for bad_name in ("", ".", "skills\\evil.md"):
        bad_name_bundle = tmp_path / f"bad_{abs(hash(bad_name))}.tar.gz"
        with tarfile.open(bad_name_bundle, "w:gz") as tar:
            data = b"x"
            ti = tarfile.TarInfo(name=bad_name)
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))
        with pytest.raises(ValueError, match="unsafe archive path"):
            imp_mod.apply_bundle(bad_name_bundle, tmp_path / "ws_badname", git_commit=False)

    # Streaming member-count limit rejects bundles exceeding _MAX_BUNDLE_MEMBERS
    monkeypatch.setattr(imp_mod, "_MAX_BUNDLE_MEMBERS", 3)
    many_bundle = tmp_path / "many.tar.gz"
    with tarfile.open(many_bundle, "w:gz") as tar:
        for i in range(5):
            data = b"ok"
            ti = tarfile.TarInfo(name=f"skills/m{i}/SKILL.md")
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))
    with pytest.raises(ValueError, match="max member limit"):
        imp_mod.apply_bundle(many_bundle, tmp_path / "ws_many", git_commit=False)
    monkeypatch.setattr(imp_mod, "_MAX_BUNDLE_MEMBERS", 5000)

    # Oversized single member in apply_bundle rejected
    bad_bundle = tmp_path / "oversized.tar.gz"
    with tarfile.open(bad_bundle, "w:gz") as tar:
        big = b"A" * (imp_mod._MAX_ASSET_BYTES + 10)
        ti = tarfile.TarInfo(name="skills/big/SKILL.md")
        ti.size = len(big)
        tar.addfile(ti, io.BytesIO(big))
    with pytest.raises(ValueError, match="size limit"):
        imp_mod.apply_bundle(bad_bundle, tmp_path / "ws_big", git_commit=False)

    # Oversized cumulative bundle rejected
    monkeypatch.setattr(imp_mod, "_MAX_BUNDLE_BYTES", 1024)
    total_bundle = tmp_path / "total_big.tar.gz"
    with tarfile.open(total_bundle, "w:gz") as tar:
        for i in range(3):
            chunk = b"B" * 600
            ti = tarfile.TarInfo(name=f"skills/s{i}/SKILL.md")
            ti.size = len(chunk)
            tar.addfile(ti, io.BytesIO(chunk))
    with pytest.raises(ValueError, match="total extracted size limit"):
        imp_mod.apply_bundle(total_bundle, tmp_path / "ws_tot", git_commit=False)
