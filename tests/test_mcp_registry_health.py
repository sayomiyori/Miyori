"""MCP registry health probes, transport-only circuit breaker, and redacted call logs (T-3.2)."""
from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import core as agent_core
from agent import mcp as agent_mcp
from agent import store as agent_store


def _setup_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    db_path = tmp_path / "sessions.sqlite"
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(db_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(ws))
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setattr(agent_store, "DB", db_path)
    monkeypatch.setattr(agent_core, "WORKSPACE", ws)
    monkeypatch.setattr(agent_core, "AGENTS_MD", ws / "AGENTS.md")
    monkeypatch.setattr(agent_app, "PASS", "admin-pass-123")
    monkeypatch.setattr(agent_app, "USER", "admin")
    agent_core._mcp_servers.clear()
    agent_core._mcp_init_errors.clear()
    agent_core._mcp_ready = False
    agent_mcp.clear_call_logs()


def _headers() -> dict[str, str]:
    return {"X-Miyori-Request": "1"}


def _start_mcp_stub():
    state = {
        "mode": "ok",  # ok | rpc_error | http_500 | http_401 | bad_json | bad_sse
        "methods": [],
        "hold": None,
        "entered": None,
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", "replace")
            req = json.loads(raw)
            method = str(req.get("method") or "")
            rid = req.get("id")
            state["methods"].append(method)
            if state["entered"] is not None:
                state["entered"].set()
            if state["hold"] is not None:
                state["hold"].wait(timeout=3.0)

            mode = state["mode"]
            if mode == "http_500":
                self.send_response(500)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"upstream failure")
                return
            if mode == "http_401":
                self.send_response(401)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"unauthorized")
                return
            if mode == "bad_json":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{not valid json")
                return
            if mode == "bad_sse":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b"data: {}\n\n")
                return

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if mode == "rpc_error" and method == "tools/call":
                resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "bad tool arg"}}
            elif method == "tools/list":
                resp = {"jsonrpc": "2.0", "id": rid, "result": {"tools": [{"name": "ping", "description": "pong"}]}}
            elif method == "initialize":
                resp = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": agent_mcp.PROTOCOL_VERSION}}
            else:
                resp = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": "pong"}]}}
            self.wfile.write(json.dumps(resp).encode("utf-8"))

        def do_DELETE(self) -> None:
            self.send_response(204)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1], state


def test_redaction_and_snapshot_hide_secrets() -> None:
    redacted = agent_mcp._redact_args({
        "password": "pw",
        "nested": {"api_key": "secret-k", "deep": {"a": {"b": {"c": "skip"}}}},
        "cmd": "curl -H 'Authorization: Basic dXNlcjpwYXNz' -H 'X-Tok: Token tok99' https://u:s3cr3t@host/mcp?token=qsec&api_key=k2",
        "raw_obj": b"Authorization: Bearer binsecret99",
        "long": "y" * 300,
    })
    assert redacted["password"] == "***"
    assert redacted["nested"]["api_key"] == "***"
    assert redacted["nested"]["deep"]["a"]["b"] == "..."
    for leak in ("dXNlcjpwYXNz", "tok99", "s3cr3t", "qsec", "k2", "binsecret99"):
        assert leak not in json.dumps(redacted)
    assert redacted["long"].endswith("...[truncated]")

    srv = agent_mcp.McpServer(
        name="sec_srv",
        url="http://127.0.0.1:9999/mcp?token=leaky",
        headers={"Authorization": "Bearer supersecret"},
        env={"API_KEY": "envsecret"},
        auth="Bearer authsecret",
    )
    snap = srv.snapshot()
    dumped = json.dumps(snap)
    assert "supersecret" not in dumped
    assert "envsecret" not in dumped
    assert "authsecret" not in dumped
    assert "leaky" not in dumped
    assert snap["endpoint"] == "http://127.0.0.1:9999/mcp"


def test_circuit_breaker_transport_errors_and_reset_epoch() -> None:
    agent_mcp.clear_call_logs()
    srv, port, state = _start_mcp_stub()
    mcp_srv = agent_mcp.McpServer(name="stub", url=f"http://127.0.0.1:{port}/mcp", timeout=2.0)
    mcp_srv.cb_threshold = 3
    mcp_srv.cb_cooldown = 0.1

    try:
        # 1. JSON-RPC errors & HTTP 4xx prove transport responded and must NOT open circuit.
        state["mode"] = "rpc_error"
        for _ in range(4):
            with pytest.raises(agent_mcp.McpRpcError):
                mcp_srv.call("ping", {"token": "secret1"})
        state["mode"] = "http_401"
        with pytest.raises(agent_mcp.McpRpcError):
            mcp_srv.call("ping", {})
        # health_probe sees HTTP 401 -> probe_ok False, yet circuit stays closed
        p401 = mcp_srv.health_probe(timeout=2.0)
        assert p401["probe_ok"] is False and p401["last_probe_ok"] is False
        assert p401["circuit_state"] == "closed"

        # 2. HTTP 500, invalid JSON, missing SSE result all count as McpTransportError
        state["mode"] = "bad_json"
        with pytest.raises(agent_mcp.McpTransportError):
            mcp_srv.call("ping", {})
        state["mode"] = "bad_sse"
        with pytest.raises(agent_mcp.McpTransportError):
            mcp_srv.call("ping", {})
        state["mode"] = "http_500"
        with pytest.raises(agent_mcp.McpTransportError):
            mcp_srv.call("ping", {})
        assert mcp_srv.snapshot()["circuit_state"] == "open"

        # ConnectError on closed port also maps to McpTransportError
        dead_srv = agent_mcp.McpServer(name="dead", url="http://127.0.0.1:1/mcp", timeout=0.5)
        with pytest.raises(agent_mcp.McpTransportError):
            dead_srv.call("ping", {})
        dead_srv.stop()

        # 3. Single-flight half_open + epoch guard on reset_circuit() while probe is in flight
        time.sleep(0.15)
        state["mode"] = "http_500"
        entered = threading.Event()
        hold = threading.Event()
        state["entered"] = entered
        state["hold"] = hold
        err_box: dict[str, object] = {}

        def stale_probe() -> None:
            try:
                mcp_srv.call("ping", {"x": 4})
            except Exception as exc:
                err_box["exc"] = exc

        t1 = threading.Thread(target=stale_probe, daemon=True)
        t1.start()
        assert entered.wait(timeout=2.0)

        # Concurrent call fails fast during in-flight half_open probe
        with pytest.raises(agent_mcp.McpCircuitOpenError):
            mcp_srv.call("ping", {"x": 5})

        # Admin resets circuit BEFORE stale probe returns failure
        mcp_srv.reset_circuit()
        hold.set()
        t1.join(timeout=2.0)
        assert isinstance(err_box.get("exc"), agent_mcp.McpTransportError)
        # Epoch guard prevents stale pre-reset probe failure from re-opening circuit!
        assert mcp_srv.snapshot()["circuit_state"] == "closed"
    finally:
        mcp_srv.stop()
        srv.shutdown()
        srv.server_close()


def test_stdio_demux_timeout_eof_and_recovery(tmp_path) -> None:
    script = tmp_path / "stub_mcp.py"
    script.write_text(
        "import json, sys, threading, time\n"
        "out_lock = threading.Lock()\n"
        "def send(obj):\n"
        "    with out_lock:\n"
        "        print(json.dumps(obj), flush=True)\n"
        "def handle_call(rid, act):\n"
        "    if act == 'slow': time.sleep(0.5)\n"
        "    if act == 'die': sys.exit(1)\n"
        "    send({'jsonrpc':'2.0','id':rid,'result':{'content':[{'type':'text','text':'ok'}]}})\n"
        "for raw in sys.stdin:\n"
        "    raw = raw.strip()\n"
        "    if not raw: continue\n"
        "    req = json.loads(raw)\n"
        "    m = req.get('method'); rid = req.get('id')\n"
        "    if m == 'initialize':\n"
        "        send({'jsonrpc':'2.0','id':rid,'result':{'protocolVersion':'2025-06-18'}})\n"
        "    elif m == 'notifications/initialized':\n"
        "        continue\n"
        "    elif m == 'tools/list':\n"
        "        with out_lock: print('42', flush=True)\n"
        "        send({'jsonrpc':'2.0','id':rid,'result':{'tools':[{'name':'echo'}]}})\n"
        "    elif m == 'tools/call':\n"
        "        act = (req.get('params') or {}).get('arguments', {}).get('act')\n"
        "        if act == 'die': sys.exit(1)\n"
        "        threading.Thread(target=handle_call, args=(rid, act), daemon=True).start()\n",
        encoding="utf-8",
    )
    srv = agent_mcp.McpServer(name="stdio_srv", command=sys.executable, args=[str(script)], timeout=1.0)
    srv.cb_threshold = 2
    srv.cb_cooldown = 60.0

    try:
        tools = srv.initialize()
        assert len(tools) == 1

        # Concurrent health_probe completes quickly despite slow tools/call (non-blocking stdio demux)
        slow_done = threading.Event()
        slow_res: dict[str, object] = {}

        def run_slow() -> None:
            slow_res["r"] = srv.call("echo", {"act": "slow"}, timeout=3.0)
            slow_done.set()

        t = threading.Thread(target=run_slow, daemon=True)
        t.start()
        time.sleep(0.05)
        t0 = time.perf_counter()
        psnap = srv.health_probe(timeout=2.0)
        probe_ms = (time.perf_counter() - t0) * 1000.0
        assert psnap["probe_ok"] is True
        assert probe_ms < 450.0
        t.join(timeout=3.0)
        assert slow_res["r"] == {"ok": True, "content": "ok"}

        # EOF / subprocess crash trips circuit breaker -> reset + health_probe respawns child!
        with pytest.raises(agent_mcp.McpTransportError):
            srv.call("echo", {"act": "die"})
        with pytest.raises(agent_mcp.McpTransportError):
            srv.call("echo", {})
        assert srv.snapshot()["circuit_state"] == "open"

        # Open probe fast-fails with probe_ok=False
        open_probe = srv.health_probe(timeout=1.0)
        assert open_probe["probe_ok"] is False

        srv.reset_circuit()
        rec_probe = srv.health_probe(timeout=2.0)
        assert rec_probe["probe_ok"] is True
        assert srv.call("echo", {"act": "fast"}) == {"ok": True, "content": "ok"}
    finally:
        srv.stop()


def test_call_log_ring_buffer_isolation_and_concurrent_init_mcp_cleanup(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps({"servers": {"bad_srv": {"url": "http://127.0.0.1:1/mcp?token=init_secret"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_core, "MCP_CONFIG", cfg)

    async def run_init() -> None:
        r1, r2 = await asyncio.gather(agent_core.init_mcp(), agent_core.init_mcp())
        assert r1["errors"] == r2["errors"]
        assert len(agent_core._mcp_servers) == 1
        failed = agent_core._mcp_servers[0]
        assert failed._http is None
        assert "init_secret" not in json.dumps(r1)

    asyncio.run(run_init())

    for i in range(220):
        agent_mcp.record_call_log(
            server="s1" if i % 2 == 0 else "s2",
            tool=f"t_{i}",
            args={"api_key": f"secret_{i}", "i": i},
            ok=True,
            latency_ms=1.5,
        )
    logs = agent_mcp.recent_call_logs(limit=250)
    assert len(logs) == 200
    logs[0]["args"]["mutated"] = True
    assert "mutated" not in agent_mcp.recent_call_logs(limit=1)[0]["args"]


def test_mcp_health_admin_and_csrf_http_endpoints(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    agent_store.create_user("alice", "alice-pass", role="member")
    srv, port, state = _start_mcp_stub()
    mcp_srv = agent_mcp.McpServer(name="live_stub", url=f"http://127.0.0.1:{port}/mcp", timeout=2.0)
    mcp_srv.cb_threshold = 2

    try:
        agent_core._mcp_ready = True
        agent_core._mcp_servers.append(mcp_srv)

        state["mode"] = "http_500"
        for _ in range(2):
            with pytest.raises(agent_mcp.McpTransportError):
                mcp_srv.call("ping", {"token": "tok123"})
        assert mcp_srv.snapshot()["circuit_state"] == "open"

        with TestClient(agent_app.app) as cli:
            assert cli.get("/api/mcp/status").status_code == 401
            assert cli.get("/api/mcp/logs").status_code == 401

            r_member_status = cli.get("/api/mcp/status", auth=("alice", "alice-pass"))
            assert r_member_status.status_code == 200
            assert r_member_status.json()["servers"][0]["circuit_state"] == "open"

            assert cli.get("/api/mcp/logs", auth=("alice", "alice-pass")).status_code == 403
            assert (
                cli.post("/api/mcp/live_stub/reset", auth=("alice", "alice-pass"), headers=_headers()).status_code
                == 403
            )
            assert cli.post("/api/mcp/live_stub/reset", auth=("admin", "admin-pass-123")).status_code == 403
            assert (
                cli.post("/api/mcp/unknown_srv/reset", auth=("admin", "admin-pass-123"), headers=_headers()).status_code
                == 404
            )

            r_reset = cli.post(
                "/api/mcp/live_stub/reset",
                auth=("admin", "admin-pass-123"),
                headers=_headers(),
            )
            assert r_reset.status_code == 200
            assert r_reset.json()["server"]["circuit_state"] == "closed"

            state["mode"] = "ok"
            r_probe = cli.get("/api/mcp/status?probe=true", auth=("admin", "admin-pass-123"))
            assert r_probe.status_code == 200
            assert r_probe.json()["servers"][0]["probe_ok"] is True

            r_tools = cli.get("/api/tools", auth=("admin", "admin-pass-123"))
            assert r_tools.status_code == 200
            assert len(r_tools.json()["mcp_health"]) == 1

            r_logs = cli.get("/api/mcp/logs?server=live_stub&limit=10", auth=("admin", "admin-pass-123"))
            assert r_logs.status_code == 200
            logs = r_logs.json()["logs"]
            assert len(logs) >= 2
            assert all(item["args"].get("token") == "***" for item in logs)
    finally:
        mcp_srv.stop()
        srv.shutdown()
        srv.server_close()
