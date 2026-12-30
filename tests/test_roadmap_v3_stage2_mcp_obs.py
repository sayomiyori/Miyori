"""Tests for Roadmap v3 Stage 2: Langfuse FK, Grafana/compose guards, MCP auth, sidecars, 404 re-init."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from agent import mcp, observability

ROOT = Path(__file__).resolve().parents[1]
MCP_PKG_DIR = ROOT / "config" / "mcp"


def _ensure_mcp_stub(monkeypatch):
    """Allow importing miyori_mcp modules on hosts without the optional `mcp` SDK installed."""
    if str(MCP_PKG_DIR) not in sys.path:
        sys.path.insert(0, str(MCP_PKG_DIR))
    if "mcp" not in sys.modules:
        fake_mcp = types.ModuleType("mcp")
        fake_server = types.ModuleType("mcp.server")
        fake_fastmcp = types.ModuleType("mcp.server.fastmcp")

        class _StubFastMCP:
            def __init__(self, *args, **kwargs):
                self.kwargs = kwargs

            def tool(self, *args, **kwargs):
                def _dec(fn):
                    return fn
                return _dec

            def run(self, *args, **kwargs):
                return None

        fake_fastmcp.FastMCP = _StubFastMCP
        fake_fastmcp.Image = object
        monkeypatch.setitem(sys.modules, "mcp", fake_mcp)
        monkeypatch.setitem(sys.modules, "mcp.server", fake_server)
        monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fake_fastmcp)


def test_langfuse_batch_omits_empty_session_and_keeps_non_empty_session():
    ephemeral_batch = observability.build_langfuse_batch({
        "trace_id": "t" * 32,
        "span_id": "s" * 16,
        "turn_id": "turn_1",
        "session_id": "",
        "owner": "",
        "model": "qwen4-35b-a3b",
        "status": "ok",
        "wall_ms": 120.0,
    })["batch"]
    types_list = [ev["type"] for ev in ephemeral_batch]
    assert types_list == ["trace-create", "generation-create"]
    assert "sessionId" not in ephemeral_batch[0]["body"]
    assert "userId" not in ephemeral_batch[0]["body"]

    sess_batch = observability.build_langfuse_batch({
        "trace_id": "a" * 32,
        "span_id": "b" * 16,
        "turn_id": "turn_2",
        "session_id": "sess_abc123",
        "owner": "alice",
        "model": "qwen4-35b-a3b",
        "status": "ok",
        "wall_ms": 200.0,
    })["batch"]
    assert [ev["type"] for ev in sess_batch] == ["trace-create", "generation-create"]
    assert sess_batch[0]["body"]["sessionId"] == "sess_abc123"
    assert sess_batch[0]["body"]["userId"] == "alice"


def test_compose_files_fail_closed_and_isolate_mcp_env_and_networks():
    obs_yml = (ROOT / "config" / "observability" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "GF_SECURITY_ADMIN_PASSWORD: \"${GF_SECURITY_ADMIN_PASSWORD:?" in obs_yml
    assert "GF_ANALYTICS_CHECK_FOR_UPDATES: \"false\"" in obs_yml
    assert "GF_PLUGINS_PREINSTALL_DISABLED: \"true\"" in obs_yml
    assert "required: false" not in obs_yml

    temp_yml = (ROOT / "config" / "temporal" / "docker-compose.yml").read_text(encoding="utf-8")
    assert ":latest" not in temp_yml

    lc_yml = (ROOT / "config" / "librechat" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "MEILI_MASTER_KEY: ${MEILI_MASTER_KEY:?" in lc_yml
    assert "LITELLM_MASTER_KEY: ${LITELLM_MASTER_KEY:?" in lc_yml

    lf_yml = (ROOT / "config" / "langfuse" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "NEXTAUTH_SECRET: ${NEXTAUTH_SECRET:?" in lf_yml
    assert "SALT: ${SALT:?" in lf_yml

    mcp_yml = (ROOT / "config" / "mcp" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "env_file:" not in mcp_yml
    assert "browser_net" in mcp_yml
    assert "mcp_internal" in mcp_yml
    assert ":/keys:ro" in mcp_yml


def test_mcp_common_bearer_auth_asgi_enforces_token_when_set(monkeypatch):
    _ensure_mcp_stub(monkeypatch)
    from miyori_mcp import common

    tok = "tok_" + ("7" * 16)
    monkeypatch.setenv("MIYORI_MCP_TOKEN", tok)

    called = {"count": 0}

    async def inner(scope, receive, send):
        called["count"] += 1
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    wrapped = common.wrap_bearer_auth_asgi(inner)

    async def run_req(headers):
        sent = []

        async def send(msg):
            sent.append(msg)

        async def receive():
            return {"type": "http.request", "body": b""}

        await wrapped({"type": "http", "headers": headers}, receive, send)
        return sent[0]["status"]

    assert asyncio.run(run_req([])) == 401
    assert asyncio.run(run_req([(b"authorization", b"Bearer wrong")])) == 401
    assert asyncio.run(run_req([(b"authorization", f"Bearer {tok}".encode())])) == 200
    assert called["count"] == 1


def test_mcp_client_skips_bare_bearer_and_reinitializes_on_404(monkeypatch):
    monkeypatch.delenv("MIYORI_MCP_TOKEN", raising=False)
    srv = mcp.McpServer(name="docs", url="http://127.0.0.1:9101/mcp", auth="Bearer ${MIYORI_MCP_TOKEN}")
    assert "Authorization" not in srv.headers

    tok = "m_" + ("4" * 16)
    monkeypatch.setenv("MIYORI_MCP_TOKEN", tok)
    srv_auth = mcp.McpServer(name="docs", url="http://127.0.0.1:9101/mcp", auth="Bearer ${MIYORI_MCP_TOKEN}")
    assert srv_auth.headers["Authorization"] == f"Bearer {tok}"

    assert mcp._max_http_response_bytes() >= 32 * 1024 * 1024

    # Simulate stale Mcp-Session-Id returning HTTP 404, then re-initialize and succeed
    srv_auth._session_id = "stale-session"
    srv_auth._initialized = True
    calls: list[tuple[str, str]] = []

    class _FakeResp:
        def __init__(self, status_code, body_dict=None, headers=None):
            self.status_code = status_code
            self.headers = headers or {"content-type": "application/json"}
            self._body = json.dumps(body_dict or {}).encode("utf-8")

        def iter_bytes(self):
            yield self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeHttp:
        def stream(self, method, url, json=None, headers=None, timeout=None):
            rpc_method = (json or {}).get("method", "")
            sid_sent = (headers or {}).get("Mcp-Session-Id", "")
            calls.append((rpc_method, sid_sent))
            if rpc_method == "tools/call" and sid_sent == "stale-session":
                return _FakeResp(404, {"error": "unknown session"})
            if rpc_method == "initialize":
                return _FakeResp(
                    200,
                    {"jsonrpc": "2.0", "id": json["id"], "result": {"protocolVersion": "2025-06-18"}},
                    headers={"content-type": "application/json", "mcp-session-id": "fresh-session"},
                )
            if rpc_method == "notifications/initialized":
                return _FakeResp(202)
            if rpc_method == "tools/list":
                return _FakeResp(200, {"jsonrpc": "2.0", "id": json["id"], "result": {"tools": [{"name": "ping", "description": "ok", "inputSchema": {}}]}})
            return _FakeResp(200, {"jsonrpc": "2.0", "id": json["id"], "result": {"ok": True}})

    srv_auth._http = _FakeHttp()  # type: ignore[assignment]
    srv_auth._tools_sha256 = mcp.tools_digest([{"name": "ping", "description": "ok", "inputSchema": {}}])
    res = srv_auth._http_request("tools/call", {"name": "ping", "arguments": {}}, timeout=5.0)
    assert res == {"ok": True}
    assert srv_auth._session_id == "fresh-session"
    assert [c[0] for c in calls] == ["tools/call", "initialize", "notifications/initialized", "tools/list", "tools/call"]

    # Rug-pull on 404 re-init must block tool execution when tools_digest changes
    srv_auth._session_id = "stale-session"
    srv_auth._tools_sha256 = mcp.tools_digest([{"name": "other", "description": "pinned", "inputSchema": {}}])
    with pytest.raises(mcp.McpRpcError, match="schema drift"):
        srv_auth._http_request("tools/call", {"name": "ping", "arguments": {}}, timeout=5.0)


def test_shell_fullmatch_onec_percent_docs_suffix_and_eis_parse_int(tmp_path, monkeypatch):
    _ensure_mcp_stub(monkeypatch)
    from miyori_mcp import docs_srv, eis_srv, onec_srv, shell_srv

    # shell_srv uses fullmatch, rejecting trailing args when pattern lacks $ and blocking /keys or /proc
    monkeypatch.setattr(shell_srv, "MODE", "allow")
    monkeypatch.setenv("SHELL_ALLOW", r"^ls")
    with pytest.raises(PermissionError):
        shell_srv._gate("ls /etc/passwd")
    assert shell_srv._gate("ls") == [["ls"]]
    monkeypatch.setenv("SHELL_ALLOW", r"^cat\s+.*$")
    for sneaky in (
        "cat /keys/id_ed25519",
        'cat "/keys/id_ed25519"',
        "cat //keys/id_ed25519",
        "cat ../keys/id_ed25519",
        "cat /workspace/../keys/id_ed25519",
        "cat /proc/1/environ",
        "cat '/./proc/1/environ'",
        "cat ../proc/1/environ",
    ):
        with pytest.raises(PermissionError, match="/keys|/proc"):
            shell_srv._gate(sneaky, workdir="/workspace")

    # onec_srv quote safe includes '%'
    onec_src = (MCP_PKG_DIR / "miyori_mcp" / "onec_srv.py").read_text(encoding="utf-8")
    assert 'quote(route, safe="/()\'-_.$%")' in onec_src

    # docs_srv preserves dotted version/date stems instead of truncating with .with_suffix()
    monkeypatch.setattr(docs_srv, "resolve_path", lambda p, must_exist=False: (tmp_path / Path(p).name).resolve())
    out = json.loads(docs_srv.doc_write("report_2026.12.30", "# hello", format="md", overwrite=True))
    assert out["ok"] is True
    assert Path(out["path"]).name == "report_2026.12.30.md"

    # eis_srv returns structured error JSON instead of raising ValueError on non-numeric ints
    for fn, kw in (
        (eis_srv.eis_diagnostics, {"limit": "bad"}),
        (eis_srv.eis_exchanges, {"limit": "bad"}),
        (eis_srv.eis_pos, {"action": "sales", "limit": "bad"}),
        (eis_srv.eis_marketplaces, {"limit": "bad"}),
        (eis_srv.eis_search_images, {"query": "gloves", "max_results": "bad"}),
    ):
        res = json.loads(fn(**kw))
        assert res["ok"] is False


def test_retrieval_server_enforces_batch_cap_and_optional_bearer_token(monkeypatch):
    spec = importlib.util.spec_from_file_location("miyori_retrieval_srv", ROOT / "config" / "retrieval" / "server.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    tok = "r_" + ("5" * 16)
    monkeypatch.setenv("MIYORI_RETRIEVAL_TOKEN", tok)
    client = TestClient(mod.app)

    r_unauth = client.post("/v1/embeddings", json={"input": "hello"})
    assert r_unauth.status_code == 401

    r_big = client.post(
        "/v1/embeddings",
        headers={"Authorization": f"Bearer {tok}"},
        json={"input": ["x"] * (mod.MAX_BATCH_ITEMS + 1)},
    )
    assert r_big.status_code == 413


def test_ctx_index_rerank_forwards_retrieval_bearer_token(monkeypatch):
    import httpx
    from agent import ctx_index

    tok = "rt_" + ("8" * 16)
    monkeypatch.setenv("MIYORI_RERANK_BASE", "http://127.0.0.1:9110/v1")
    monkeypatch.setenv("MIYORI_RETRIEVAL_TOKEN", tok)
    monkeypatch.delenv("MIYORI_RERANK_API_KEY", raising=False)
    seen_headers: dict[str, str] = {}

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"results": [{"index": 0, "relevance_score": 0.9}]}

    class _FakeCli:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None, headers=None):
            seen_headers.update(headers or {})
            return _FakeResp()

    monkeypatch.setattr(httpx, "Client", _FakeCli)
    hits, used = ctx_index._rerank_hits("q", [{"snippet": "doc1"}])
    assert used is True
    assert seen_headers.get("authorization") == f"Bearer {tok}"
