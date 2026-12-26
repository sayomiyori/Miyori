"""Audit verification tests for gateway, registry, hub, traceproxy, and miyori-model CLI."""
from __future__ import annotations

import asyncio
import base64
import importlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

from fastapi.testclient import TestClient
import httpx
import pytest


# ---------------------------------------------------------------- gateway

def test_gateway_end_to_end_proxy_half_close_502_400_and_ws(monkeypatch: pytest.MonkeyPatch) -> None:
    from gateway import gateway

    async def _run() -> None:
        async def _backend_app(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            raw = await reader.read(65536)
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(raw)).encode() + b"\r\nConnection: close\r\n\r\n" + raw)
            await writer.drain()
            writer.close()

        backend = await asyncio.start_server(_backend_app, "127.0.0.1", 0)
        bport = backend.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, "FRONTEND", ("127.0.0.1", bport))
        monkeypatch.setattr(gateway, "AGENT", ("127.0.0.1", bport))

        # Closed port for 502 test
        dead_srv = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
        dead_port = dead_srv.sockets[0].getsockname()[1]
        dead_srv.close()
        await dead_srv.wait_closed()
        monkeypatch.setattr(gateway, "HUB", ("127.0.0.1", dead_port))
        monkeypatch.setattr(
            gateway,
            "ROUTES",
            (("/hub", ("127.0.0.1", dead_port)), ("/agent", ("127.0.0.1", bport))),
        )

        gw = await asyncio.start_server(gateway.handle, "127.0.0.1", 0)
        gport = gw.sockets[0].getsockname()[1]
        try:
            # 1. Valid proxy + client half-close (write_eof) still receives full response
            r, w = await asyncio.open_connection("127.0.0.1", gport)
            w.write(b"POST /agent/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\n\r\nhello")
            await w.drain()
            w.write_eof()
            resp = await asyncio.wait_for(r.read(), timeout=3.0)
            w.close()
            assert b"200 OK" in resp and b"POST /echo HTTP/1.1" in resp and resp.endswith(b"hello")

            # 2. Malformed HTTP returns 400
            r, w = await asyncio.open_connection("127.0.0.1", gport)
            w.write(b"garbage\r\n\r\n")
            await w.drain()
            bad_resp = await asyncio.wait_for(r.read(), timeout=3.0)
            w.close()
            assert bad_resp.startswith(b"HTTP/1.1 400")

            # 3. Dead upstream returns 502
            r, w = await asyncio.open_connection("127.0.0.1", gport)
            w.write(b"GET /hub/api/state HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            await w.drain()
            err_resp = await asyncio.wait_for(r.read(), timeout=3.0)
            w.close()
            assert err_resp.startswith(b"HTTP/1.1 502")

            # 4. WebSocket upgrade parser accepts extra spaces
            raw_ws = b"GET /agent/ws HTTP/1.1\r\nHost: x\r\nUpgrade:   websocket\r\n\r\n"
            rewritten, _ = gateway.rewrite(raw_ws)
            assert b"Connection: close" not in rewritten
        finally:
            gw.close()
            await gw.wait_closed()
            backend.close()
            await backend.wait_closed()

    asyncio.run(_run())


def test_gateway_slow_header_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from gateway import gateway

    monkeypatch.setattr(gateway, "HEADER_TIMEOUT", 0.08)

    async def _run() -> None:
        gw = await asyncio.start_server(gateway.handle, "127.0.0.1", 0)
        gport = gw.sockets[0].getsockname()[1]
        try:
            r, w = await asyncio.open_connection("127.0.0.1", gport)
            w.write(b"GET / HTTP/1.1\r\nHost: slow")  # incomplete headers, no \r\n\r\n
            await w.drain()
            data = await asyncio.wait_for(r.read(), timeout=2.0)
            assert data == b""
            w.close()
        finally:
            gw.close()
            await gw.wait_closed()

    asyncio.run(_run())


# ---------------------------------------------------------------- registry

def test_registry_launch_timeout_cleans_child_and_stop_checks_terminate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from models import registry

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    weight = tmp_path / "w.gguf"
    weight.write_bytes(b"gguf")
    bin_file = tmp_path / "seppia"
    bin_file.write_bytes(b"bin")
    data = {
        "policy": {"evict": False, "reserve_mib": 0, "boot_timeout": 0.05},
        "defaults": {"backend": "seppia"},
        "roles": {"agent": "m0"},
        "profiles": {
            "m0": {
                "backend": "seppia",
                "gpus": [0],
                "port": 9199,
                "bin": str(bin_file),
                "model_path": str(weight),
                "context": {"default": 524288, "max": 524288},
            }
        },
    }
    (models_dir / "profiles.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(registry, "CATALOG", models_dir / "profiles.json")
    monkeypatch.setattr(registry, "STATE", models_dir / "state.json")
    monkeypatch.setattr(registry, "LOCK", models_dir / "state.lock")
    monkeypatch.setattr(registry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(registry, "ROOT", tmp_path)

    terminated: list[int] = []

    class _Proc:
        pid = 424242

        def poll(self):
            return None

    monkeypatch.setattr(registry.subprocess, "Popen", lambda *a, **kw: _Proc())
    monkeypatch.setattr(registry, "_health", lambda port: False)
    monkeypatch.setattr(registry, "_identity", lambda pid: "id-100")
    monkeypatch.setattr(registry, "_alive", lambda pid, platform=None: True)
    monkeypatch.setattr(registry, "_same_process", lambda pid, ident: True)
    monkeypatch.setattr(registry.time, "sleep", lambda s: None)
    monkeypatch.setattr(registry, "_terminate", lambda pid, timeout=None, platform=None: terminated.append(pid) or True)

    with pytest.raises(registry.RegistryError) as exc:
        registry.launch("m0")
    assert terminated == [424242]
    assert "not up after 0.05s" in str(exc.value)
    assert "m0" not in json.loads((models_dir / "state.json").read_text(encoding="utf-8")).get("running", {})

    # stop() must return ok: False and keep running entry if _terminate fails
    (models_dir / "state.json").write_text(
        json.dumps({"running": {"m0": {"pid": 424242, "port": 9199, "started": 100, "identity": "id-100"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "_terminate", lambda pid, timeout=None, platform=None: False)
    stop_res = registry.stop("m0")
    assert stop_res["ok"] is False
    assert "m0" in json.loads((models_dir / "state.json").read_text(encoding="utf-8"))["running"]


# ---------------------------------------------------------------- hub & model_tests

def test_hub_sqlite_schema_version_503_and_rate_limit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from agent import security

    monkeypatch.setenv("MIYORI_AUTH_MAX_FAILURES", "3")
    monkeypatch.setenv("MIYORI_AUTH_WINDOW_S", "60")
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_BENCH_DB", str(tmp_path / "hub.sqlite"))
    monkeypatch.setenv("MIYORI_MODELS_FILE", str(tmp_path / "profiles.json"))
    (tmp_path / "profiles.json").write_text('{"profiles": {}, "roles": {}}', encoding="utf-8")

    try:
        security.auth_limiter.reset()
        import hub.app as hub_app

        importlib.reload(hub_app)
        cli = TestClient(hub_app.app)
        assert cli.get("/").status_code == 503

        monkeypatch.setenv("MIYORI_PASS", "top-secret")
        importlib.reload(hub_app)
        cli = TestClient(hub_app.app)
        assert cli.get("/", auth=("admin", "top-secret")).status_code == 200

        with sqlite3.connect(tmp_path / "hub.sqlite") as con:
            uv = con.execute("PRAGMA user_version").fetchone()[0]
        assert int(uv) == hub_app.HUB_SCHEMA_VERSION

        # 3 bad attempts -> 4th returns 429 with Retry-After
        for _ in range(3):
            r_bad = cli.get("/api/state", auth=("admin", "wrong"))
            assert r_bad.status_code == 401
        r_lim = cli.get("/api/state", auth=("admin", "wrong"))
        assert r_lim.status_code == 429
        assert "Retry-After" in r_lim.headers
    finally:
        security.auth_limiter.reset()


def test_model_tests_ctx_needle_lives_inside_haystack_not_prompt() -> None:
    from hub import model_tests

    msgs = model_tests._ctx_messages(words=200)
    content = msgs[-1]["content"]
    head, sep, question = content.rpartition("\n\nA verification code ")
    assert sep
    assert "ORCHID-7731" in head
    assert "ORCHID-7731" not in question
    assert any(t.id == "ctx" and callable(t.messages) for t in model_tests.TESTS)


# ---------------------------------------------------------------- traceproxy

def test_traceproxy_tail_decode_speed_and_non_json_502(monkeypatch: pytest.MonkeyPatch) -> None:
    from traceproxy import trace_proxy

    # 100 tokens over 1.2s with 0.2s TTFT -> decode interval = 1.0s -> 100.0 tok/s
    out = trace_proxy._tail("m", elapsed=1.2, ttft=0.2, tokens=100, usage={}, timings={}, finish="stop")
    assert "**100.0 tok/s**" in out
    assert "TTFT 200 ms" in out

    class _FakeUpstreamResp:
        status_code = 502
        content = b"Bad Gateway HTML"
        text = "Bad Gateway HTML"
        headers = {"content-type": "text/html"}

        def json(self):
            raise ValueError("not json")

    class _FakeAsyncCli:
        def __init__(self, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, *args, **kwargs):
            return _FakeUpstreamResp()

        async def request(self, *args, **kwargs):
            return _FakeUpstreamResp()

    monkeypatch.setattr(trace_proxy.httpx, "AsyncClient", _FakeAsyncCli)
    cli = TestClient(trace_proxy.app)
    r_chat = cli.post("/v1/chat/completions", json={"model": "m", "messages": [{"role": "user", "content": "hi"}]})
    assert r_chat.status_code == 502
    assert "Bad Gateway HTML" in r_chat.json()["detail"]

    r_pass = cli.get("/v1/some/raw/page")
    assert r_pass.status_code == 502
    assert r_pass.text == "Bad Gateway HTML"


def test_trace_aggregator_unknown_model_returns_404_not_silent_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    from traceproxy import aggregator

    async def _empty_refresh(force: bool = False):
        aggregator._registry = {"known-model": {"base": "http://127.0.0.1:8003", "token": ""}}
        return aggregator._registry

    monkeypatch.setattr(aggregator, "refresh_registry", _empty_refresh)
    cli = TestClient(aggregator.app)
    r = cli.post("/v1/chat/completions", json={"model": "nonexistent-model", "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 404
    assert "nonexistent-model" in r.text


# ---------------------------------------------------------------- bin/miyori-model.py

def test_miyori_model_cli_switch_flags_and_stop_failure_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    cli_path = Path(__file__).resolve().parents[1] / "bin" / "miyori-model.py"
    spec = importlib.util.spec_from_file_location("miyori_model_cli", cli_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    called: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(mod.registry, "switch", lambda r, m, start=True: called.append((r, m, start)) or {"ok": True})
    rc = mod.main(["switch", "--no-start", "agent", "qwen4-35b-a3b"])
    assert rc == 0
    assert called == [("agent", "qwen4-35b-a3b", False)]

    monkeypatch.setattr(mod.registry, "stop", lambda m: {"ok": False, "model": m, "error": "still alive"})
    assert mod.main(["stop", "qwen4-35b-a3b"]) == 1
    _ = capsys.readouterr()


def test_gateway_http_completes_without_client_half_close_and_rewrites_xff(monkeypatch: pytest.MonkeyPatch) -> None:
    from gateway import gateway

    raw = b"GET /agent/ping HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Forwarded-For: 1.2.3.4\r\n\r\n"
    rewritten, backend = gateway.rewrite(raw, client_ip="203.0.113.5")
    assert backend == gateway.AGENT
    assert b"X-Forwarded-For: 1.2.3.4" not in rewritten
    assert b"X-Forwarded-For: 203.0.113.5" in rewritten

    async def _run() -> None:
        async def _backend_app(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
            await writer.drain()
            writer.close()

        backend_srv = await asyncio.start_server(_backend_app, "127.0.0.1", 0)
        bport = backend_srv.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, "AGENT", ("127.0.0.1", bport))
        monkeypatch.setattr(gateway, "ROUTES", (("/agent", ("127.0.0.1", bport)),))

        gw = await asyncio.start_server(gateway.handle, "127.0.0.1", 0)
        gport = gw.sockets[0].getsockname()[1]
        try:
            r, w = await asyncio.open_connection("127.0.0.1", gport)
            w.write(b"GET /agent/ping HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            await w.drain()
            # Intentionally do NOT call w.write_eof() — gateway must not hang after upstream closes.
            resp = await asyncio.wait_for(r.read(), timeout=1.5)
            w.close()
            assert resp.endswith(b"ok")
        finally:
            gw.close()
            await gw.wait_closed()
            backend_srv.close()
            await backend_srv.wait_closed()

    asyncio.run(_run())
