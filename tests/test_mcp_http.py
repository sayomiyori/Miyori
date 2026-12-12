"""Streamable-HTTP MCP client tests (T-3.4 / ADR-0009) against a real loopback server."""
from __future__ import annotations

import base64
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent import mcp


class _FastHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        super().server_bind()


@pytest.fixture()
def mcp_http_server():
    records: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # noqa: A002
            return

        def do_DELETE(self) -> None:  # noqa: N802
            records.append({"method": "DELETE", "sid": self.headers.get("Mcp-Session-Id")})
            self.send_response(200)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            records.append({
                "method": body.get("method"),
                "auth": self.headers.get("Authorization"),
                "proto": self.headers.get("MCP-Protocol-Version"),
                "sid": self.headers.get("Mcp-Session-Id"),
            })
            if self.headers.get("Authorization") != "Bearer tok-123":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b"unauthorized")
                return

            rpc_method = body.get("method")
            rid = body.get("id")
            if rpc_method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return

            if rpc_method == "initialize":
                resp = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": mcp.PROTOCOL_VERSION}}
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "sess-abc")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if rpc_method == "tools/list":
                resp = {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {"tools": [{"name": "ping", "description": "pong", "inputSchema": {"type": "object"}}]},
                }
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if rpc_method == "tools/call":
                tname = (body.get("params") or {}).get("name")
                if tname == "sse_tool":
                    event = {"jsonrpc": "2.0", "id": rid,
                             "result": {"content": [{"type": "text", "text": "from-sse"}], "isError": False}}
                    raw = ("event: message\ndata: " + json.dumps(event) + "\n\n").encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                if tname == "img_tool":
                    b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
                    resp = {"jsonrpc": "2.0", "id": rid,
                            "result": {"content": [{"type": "image", "data": b64, "mimeType": "image/png"}],
                                       "isError": False}}
                    raw = json.dumps(resp).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                if tname == "rpc_fail":
                    resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "boom"}}
                    raw = json.dumps(resp).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                resp = {"jsonrpc": "2.0", "id": rid,
                        "result": {"content": [{"type": "text", "text": "ok-json"}], "isError": False}}
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

    srv = _FastHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv.server_port, records
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_mcp_lifecycle_sse_and_image_saving(mcp_http_server, tmp_path, monkeypatch):
    port, records = mcp_http_server
    monkeypatch.setattr(mcp, "WORKSPACE", tmp_path)
    monkeypatch.setenv("TEST_MCP_TOKEN", "tok-123")

    srv = mcp.McpServer(
        name="demo-http",
        url=f"http://127.0.0.1:{port}/mcp",
        auth="Bearer ${TEST_MCP_TOKEN}",
        timeout=15.0,
    )
    try:
        listed = srv.initialize()
        assert [t["name"] for t in listed] == ["ping"]

        res_json = srv.call("ping", {})
        assert res_json == {"ok": True, "content": "ok-json"}

        res_sse = srv.call("sse_tool", {})
        assert res_sse == {"ok": True, "content": "from-sse"}

        res_img = srv.call("img_tool", {})
        assert res_img["ok"] is True
        assert res_img["content"].startswith("[image saved: media/mcp_demo-http_")
        saved = list((tmp_path / "media").glob("mcp_demo-http_*.png"))
        assert len(saved) == 1
        assert saved[0].read_bytes().startswith(b"\x89PNG")

        with pytest.raises(mcp.McpError, match="boom"):
            srv.call("rpc_fail", {})
    finally:
        srv.stop()

    methods = [r["method"] for r in records]
    assert methods[:3] == ["initialize", "notifications/initialized", "tools/list"]
    assert methods[-1] == "DELETE"
    assert records[2]["sid"] == "sess-abc"
    assert records[0]["auth"] == "Bearer tok-123"


def test_http_mcp_auth_failure_raises_mcp_error(mcp_http_server):
    port, _ = mcp_http_server
    srv = mcp.McpServer(name="bad-auth", url=f"http://127.0.0.1:{port}/mcp", auth="Bearer wrong")
    try:
        with pytest.raises(mcp.McpError, match="HTTP 401"):
            srv.initialize()
    finally:
        srv.stop()


def test_load_servers_accepts_http_and_stdio_while_skipping_disabled(tmp_path):
    cfg = {
        "servers": {
            "stdio_ok": {"command": "npx", "args": ["-y", "pkg"]},
            "http_ok": {"url": "http://127.0.0.1:9100/mcp", "auth": "Bearer ${X}", "timeout_ms": 15000},
            "off": {"url": "http://127.0.0.1:9101/mcp", "disabled": True},
            "empty": {"purpose": "broken"},
        }
    }
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    servers = mcp.load_servers(path)
    assert [s.name for s in servers] == ["stdio_ok", "http_ok"]
    assert servers[1].url == "http://127.0.0.1:9100/mcp"
    assert servers[1].timeout == 15.0
