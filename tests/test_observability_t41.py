"""Tests for Slice 3 (T-4.1): W3C traceparent, turn spans, OTLP export, regression alert, Grafana."""
from __future__ import annotations

import importlib
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import httpx


def test_engine_health_keeps_profile_identity_and_skips_media(monkeypatch):
    from types import SimpleNamespace

    from agent import telemetry

    cards = [
        {"id": "comfyui", "base": "http://127.0.0.1:8180", "backend": "external", "context": {"max": 0}},
        {"id": "chat-vllm", "base": "http://127.0.0.1:8000", "backend": "vllm", "context": {"max": 65536}},
    ]
    monkeypatch.setattr(telemetry.core, "default_model", lambda: "comfyui")
    monkeypatch.setattr(telemetry.core, "endpoint_info", lambda _: (
        cards[0]["base"], "Media Router", "", "local", None,
    ))
    monkeypatch.setattr(telemetry, "model_registry", SimpleNamespace(status=lambda: {"models": cards}))
    probes = []

    def health(request):
        probes.append((request.url.port, request.url.path))
        if request.url.path == "/health":
            return httpx.Response(200, json={"model": "remote-served-alias"})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(health))
    monkeypatch.setattr(telemetry.httpx, "Client", lambda **_: client)
    engine, _ = telemetry._probe_engine()
    assert probes == [(8000, "/v1/stats"), (8000, "/health")]
    assert engine["online"] and engine["model"] == "remote-served-alias"
    assert engine["model_id"] == "chat-vllm" and engine["backend"] == "vllm"
    assert engine["kv"]["max_tokens"] == 0


def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))

    from agent import app as agent_app, core, mcp, observability, providers, store, telemetry, tools

    importlib.reload(observability)
    importlib.reload(providers)
    importlib.reload(store)
    importlib.reload(tools)
    importlib.reload(mcp)
    importlib.reload(core)
    importlib.reload(telemetry)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return agent_app, core, mcp, observability, store, telemetry


def test_traceparent_parse_redact_jsonl_and_otlp(monkeypatch, tmp_path):
    _, _, mcp, observability, _, _ = _setup(monkeypatch, tmp_path)

    tid = "0af7651916cd43dd8448eb211c80319c"
    spid = "b7ad6b7169203331"
    parsed = observability.parse_traceparent(f"00-{tid}-{spid}-01")
    assert parsed == (tid, spid, "01")
    assert observability.parse_traceparent("00-" + ("0" * 32) + "-" + spid + "-01") is None
    assert observability.parse_traceparent("bad-header") is None

    tok, ctx = observability.set_trace_context(f"00-{tid}-{spid}-01")
    try:
        assert ctx["trace_id"] == tid
        assert ctx["parent_span_id"] == spid
        assert ctx["span_id"] != spid
        srv = mcp.McpServer(name="dummy", url="http://127.0.0.1:9999/mcp")
        assert srv._http_headers()["traceparent"] == ctx["traceparent"]
    finally:
        observability.reset_trace_context(tok)

    received: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            received.append(json.loads(self.rfile.read(length).decode("utf-8")))
            self.send_response(200)
            self.end_headers()

    otlp_srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=otlp_srv.serve_forever, daemon=True).start()
    try:
        log_file = tmp_path / "logs" / "turns.jsonl"
        monkeypatch.setenv("MIYORI_TURN_LOG", str(log_file))
        monkeypatch.setenv("MIYORI_OTLP_ENDPOINT", f"http://127.0.0.1:{otlp_srv.server_port}")

        span = observability.record_turn_span(
            turn_id="turn_abc",
            session_id="sess_1",
            owner="admin",
            model="qwen4-35b-a3b",
            status="failed",
            steps=2,
            wall_ms=145.5,
            ttft_ms=22.4,
            decode_tok_s=142.8,
            usage={"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
            error="auth error Bearer supersecret-jwt-123 and sk-ant-secret99999999",
            trace_ctx=ctx,
            async_otlp=False,
        )
        assert "supersecret-jwt-123" not in span["error"]
        assert "sk-ant-secret99999999" not in span["error"]
        assert "[REDACTED]" in span["error"]

        lines = log_file.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        logged = json.loads(lines[0])
        assert logged["trace_id"] == tid
        assert logged["ttft_ms"] == 22.4
        assert "supersecret-jwt-123" not in lines[0]

        assert len(received) == 1
        otlp_span = received[0]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        assert otlp_span["traceId"] == tid
        assert otlp_span["status"]["code"] == 2
    finally:
        otlp_srv.shutdown()
        otlp_srv.server_close()


def test_turns_migration_traceparent_propagation_and_regression(monkeypatch, tmp_path):
    db_file = tmp_path / "sessions.sqlite"
    # Pre-seed legacy turns table without new observability columns to verify ALTER TABLE migration
    con = sqlite3.connect(db_file)
    con.execute(
        "CREATE TABLE turns(id TEXT PRIMARY KEY, session_id TEXT NOT NULL, owner TEXT NOT NULL DEFAULT '', "
        "model TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'working', steps INTEGER NOT NULL DEFAULT 0, "
        "error TEXT NOT NULL DEFAULT '', started REAL NOT NULL, updated REAL NOT NULL, finished REAL)"
    )
    con.commit()
    con.close()

    agent_app, core, _, _, store, telemetry = _setup(monkeypatch, tmp_path)

    seen_headers: list[dict[str, str]] = []

    class LlmHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            seen_headers.append({k.lower(): v for k, v in self.headers.items()})
            chunks = [
                {"choices": [{"delta": {"content": "pong"}}]},
                {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9}},
            ]
            body = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
            raw = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    llm_srv = ThreadingHTTPServer(("127.0.0.1", 0), LlmHandler)
    threading.Thread(target=llm_srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(core, "model_registry", None)
        monkeypatch.setattr(core, "MODEL_BASE", f"http://127.0.0.1:{llm_srv.server_port}")
        cli = TestClient(agent_app.app)
        hdr = {"X-Miyori-Request": "1"}
        assert cli.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"}).status_code == 200
        trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
        incoming_tp = f"00-{trace_id}-00f067aa0ba902b7-01"
        r = cli.post(
            "/api/chat",
            headers={**hdr, "traceparent": incoming_tp},
            json={"text": "ping", "ephemeral": False},
        )
        assert r.status_code == 200
        resp_tp = r.headers.get("traceparent") or ""
        assert resp_tp.startswith(f"00-{trace_id}-")
        assert seen_headers and seen_headers[0]["traceparent"].startswith(f"00-{trace_id}-")

        turns = store.list_turns(limit=5)
        assert len(turns) == 1
        assert turns[0]["status"] == "completed", turns[0]
        assert turns[0]["trace_id"] == trace_id
        assert turns[0]["wall_ms"] is not None
        assert turns[0]["ttft_ms"] is not None
    finally:
        llm_srv.shutdown()
        llm_srv.server_close()

    # Telemetry regression >3% vs <=3%
    monkeypatch.setenv("MIYORI_BASELINE_DECODE_TPS", "150")
    monkeypatch.setattr(telemetry, "_read_gpus_nvidia_smi", lambda: [])
    monkeypatch.setattr(
        telemetry,
        "_probe_engine",
        lambda: ({"online": True, "model": "qwen4", "backend": "seppia", "last_request": {"decode_tok_s": 147.0}}, None),
    )
    ok_snap = telemetry.collect_telemetry()
    assert ok_snap["regression"]["regression_pct"] == 2.0
    assert ok_snap["regression"]["alert"] is False
    assert "miyori_direct_regression_alert 0" in telemetry.format_prometheus(ok_snap)

    monkeypatch.setattr(
        telemetry,
        "_probe_engine",
        lambda: ({"online": True, "model": "qwen4", "backend": "seppia", "last_request": {"decode_tok_s": 68.7, "generated_tokens": 2}}, None),
    )
    short_snap = telemetry.collect_telemetry()
    assert short_snap["regression"]["sample_skipped"] is True
    assert short_snap["regression"]["alert"] is False

    monkeypatch.setattr(
        telemetry,
        "_probe_engine",
        lambda: ({"online": True, "model": "qwen4", "backend": "seppia", "last_request": {"decode_tok_s": 140.0, "generated_tokens": 64}}, None),
    )
    bad_snap = telemetry.collect_telemetry()
    assert bad_snap["regression"]["sample_skipped"] is False
    assert bad_snap["regression"]["regression_pct"] == 6.67
    assert bad_snap["regression"]["alert"] is True
    prom = telemetry.format_prometheus(bad_snap)
    assert "miyori_direct_decode_regression_pct 6.67" in prom
    assert "miyori_direct_regression_alert 1" in prom

    grafana_path = Path("config/grafana/miyori-observability.json")
    dash = json.loads(grafana_path.read_text(encoding="utf-8"))
    exprs = [t["expr"] for p in dash["panels"] for t in p.get("targets", [])]
    assert "miyori_direct_decode_regression_pct" in exprs
    assert "miyori_direct_regression_alert" in exprs
