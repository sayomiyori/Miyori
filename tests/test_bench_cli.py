"""Benchmark CLI (T-4.2) unit and end-to-end mock server tests."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import threading

import pytest

_BENCH_PATH = Path(__file__).resolve().parent.parent / "bin" / "miyori-bench.py"
_SPEC = importlib.util.spec_from_file_location("miyori_bench", _BENCH_PATH)
assert _SPEC is not None and _SPEC.loader is not None
bench = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bench)


def _start_bench_stub():
    state = {"raw": 0, "agent": 0, "mcp": 0, "mcp_mode": "sse", "agent_models": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            if self.path.startswith("/v1/models"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"data": [{"id": "stub-qwen"}]}).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode("utf-8", "replace")
            if self.path.startswith("/v1/chat/completions"):
                state["raw"] += 1
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                c = json.dumps({"choices": [{"delta": {"content": "pong"}}], "usage": {"completion_tokens": 2}})
                self.wfile.write(f"data: {c}\n\ndata: [DONE]\n\n".encode("utf-8"))
                return
            if self.path.startswith("/api/chat"):
                state["agent"] += 1
                req = json.loads(body)
                state["agent_models"].append(req.get("model"))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                ev1 = json.dumps({"type": "assistant", "text": "pong"})
                ev2 = json.dumps({"type": "done", "tok_s": 500.0, "usage": {"completion_tokens": 2}})
                ev3 = json.dumps({"type": "eof"})
                self.wfile.write(f"data: {ev1}\n\ndata: {ev2}\n\ndata: {ev3}\n\n".encode("utf-8"))
                return
            if self.path.startswith("/mcp"):
                state["mcp"] += 1
                req = json.loads(body)
                rid = req.get("id")
                mode = state["mcp_mode"]
                self.send_response(200)
                self.send_header("Mcp-Session-Id", "bench-sess-1")
                if mode == "rpc_error" and req.get("method") == "tools/list":
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "boom"}}).encode("utf-8"))
                    return
                if mode == "sse":
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    if rid is not None:
                        ev = json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"tools": []}})
                        self.wfile.write(f"event: message\ndata: {ev}\n\n".encode("utf-8"))
                    return
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"tools": []}}).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1], state


def test_local_url_discovery_and_regression_math(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert bench.is_local_url("http://127.0.0.1:8003") is True
    assert bench.is_local_url("http://localhost:9444") is True
    assert bench.is_local_url("http://192.168.1.50:8003") is True
    assert bench.is_local_url("https://api.openai.com/v1") is False

    fake_root = tmp_path / "repo"
    (fake_root / "agent").mkdir(parents=True)
    (fake_root / "agent" / "mcp.json").write_text(
        json.dumps({
            "servers": {
                "browser-fast": {"url": "http://127.0.0.1:9100/mcp", "auth": "Bearer ${MISSING_TOK}"},
                "docs": {"url": "http://127.0.0.1:9101/mcp"},
            }
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(bench, "ROOT", fake_root)
    url, hdrs = bench._discover_mcp_target("")
    assert url == "http://127.0.0.1:9101/mcp"
    assert hdrs == {}

    monkeypatch.setenv("MISSING_TOK", "tok_xyz")
    url2, hdrs2 = bench._discover_mcp_target("")
    assert url2 == "http://127.0.0.1:9100/mcp"
    assert hdrs2 == {"Authorization": "Bearer tok_xyz"}

    assert bench.percentile([], 50) == 0.0
    assert bench.percentile([12.5], 95) == 12.5
    assert bench.percentile([10.0, 20.0, 30.0, 40.0], 50) == 25.0
    assert bench.percentile([10.0, 20.0, 30.0, 40.0], 95) == pytest.approx(38.5)

    summary = bench.summarize_samples([
        {"ttft_ms": 10.0, "decode_tok_s": 100.0},
        {"ttft_ms": 20.0, "decode_tok_s": 80.0},
        {"ttft_ms": 30.0, "decode_tok_s": 90.0},
    ])
    assert summary["count"] == 3
    assert summary["metrics"]["ttft_ms"]["median"] == 20.0
    assert summary["metrics"]["ttft_ms"]["p95"] == pytest.approx(29.0)
    assert summary["metrics"]["decode_tok_s"]["median"] == 90.0

    baseline = {"results": {"raw": {"metrics": {"ttft_ms": {"median": 10.0}, "decode_tok_s": {"median": 100.0}}}}}
    current_ok = {"results": {"raw": {"metrics": {"ttft_ms": {"median": 10.4}, "decode_tok_s": {"median": 97.0}}}}}
    assert bench.compare_baseline(current_ok, baseline, threshold_pct=5.0) == []

    current_bad = {"results": {"raw": {"metrics": {"ttft_ms": {"median": 12.0}, "decode_tok_s": {"median": 80.0}}}}}
    regs = bench.compare_baseline(current_bad, baseline, threshold_pct=5.0)
    assert len(regs) == 2
    assert {r["metric"] for r in regs} == {"ttft_ms", "decode_tok_s"}


def test_bench_cli_e2e_sse_errors_and_regression_exit(tmp_path: Path) -> None:
    srv, port, state = _start_bench_stub()
    out_dir = tmp_path / "reports"
    base = f"http://127.0.0.1:{port}"
    try:
        rc = bench.run_benchmark([
            "--mode", "all",
            "--runs", "2",
            "--warmup", "1",
            "--model-url", base,
            "--agent-url", base,
            "--mcp-url", f"{base}/mcp",
            "--out-dir", str(out_dir),
        ])
        assert rc == 0
        assert state["raw"] == 3
        assert state["agent"] == 3
        assert state["mcp"] >= 3
        jsons = list(out_dir.glob("bench-*.json"))
        mds = list(out_dir.glob("bench-*.md"))
        assert len(jsons) == 1 and len(mds) == 1
        data = json.loads(jsons[0].read_text(encoding="utf-8"))
        assert data["model_name"] == "stub-qwen"
        assert set(data["results"].keys()) == {"raw", "agent", "mcp"}
        assert "median" in data["results"]["raw"]["metrics"]["ttft_ms"]
        assert "p95" in data["results"]["raw"]["metrics"]["ttft_ms"]

        # Running agent mode alone without --model-name omits hardcoded 'local-model' override.
        rc_agent = bench.run_benchmark([
            "--mode", "agent",
            "--runs", "1",
            "--warmup", "0",
            "--agent-url", base,
            "--no-write",
        ])
        assert rc_agent == 0
        assert state["agent_models"][-1] is None

        # MCP JSON-RPC error inside HTTP 200 raises RuntimeError rather than recording ok.
        state["mcp_mode"] = "rpc_error"
        with pytest.raises(RuntimeError, match="MCP RPC error"):
            bench.run_benchmark([
                "--mode", "mcp",
                "--runs", "1",
                "--warmup", "0",
                "--mcp-url", f"{base}/mcp",
                "--no-write",
            ])

        baseline = tmp_path / "baseline.json"
        baseline.write_text(
            json.dumps({
                "results": {
                    "raw": {"metrics": {"ttft_ms": {"median": 0.001}}},
                }
            }),
            encoding="utf-8",
        )
        rc_fail = bench.run_benchmark([
            "--mode", "raw",
            "--runs", "2",
            "--warmup", "0",
            "--model-url", base,
            "--baseline", str(baseline),
            "--fail-regression-pct", "5",
            "--no-write",
        ])
        assert rc_fail == 2
    finally:
        srv.shutdown()
        srv.server_close()
