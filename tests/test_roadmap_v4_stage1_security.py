"""Roadmap v4 Stage 1 (HAR-262) P0 security, RBAC, and DoS hardening tests."""
from __future__ import annotations

import asyncio
import gzip
import importlib.util
import io
import json
import os
from pathlib import Path
import secrets
import sys
import time
import types
import zipfile

import pytest
from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import core, ctx_index, doc_ingest, mcp, security, store, tools, workflows
from models import registry

ROOT = Path(__file__).resolve().parents[1]
MCP_PKG_DIR = ROOT / "config" / "mcp"


def _ensure_mcp_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    if str(MCP_PKG_DIR) not in sys.path:
        monkeypatch.syspath_prepend(str(MCP_PKG_DIR))
    if "mcp.server.fastmcp" not in sys.modules:
        mcp_pkg = types.ModuleType("mcp")
        srv_pkg = types.ModuleType("mcp.server")
        fm_mod = types.ModuleType("mcp.server.fastmcp")

        class _FakeFastMCP:
            def __init__(self, *args, **kwargs):
                pass

            def tool(self, *args, **kwargs):
                def _dec(fn):
                    return fn

                return _dec

            def run(self, *args, **kwargs):
                return None

        fm_mod.FastMCP = _FakeFastMCP  # type: ignore[attr-defined]
        fm_mod.Image = None  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "mcp", mcp_pkg)
        monkeypatch.setitem(sys.modules, "mcp.server", srv_pkg)
        monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fm_mod)


def _load_script(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_shell_srv_blocks_root_glued_flags_and_outside_roots(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_mcp_stub(monkeypatch)
    from miyori_mcp import shell_srv

    monkeypatch.setattr(shell_srv, "MODE", "allow")
    monkeypatch.setenv("SHELL_ALLOW", r"^(?:rg|cat|find)\s+.*$")
    monkeypatch.setenv("WORKSPACE", "/workspace")
    monkeypatch.delenv("DOCS_ROOTS", raising=False)

    for forbidden in (
        "find /",
        "rg secret /",
        "cat ../..",
        "rg -f/keys/id_ed25519 .",
        "cat -v/proc/1/environ",
        "rg --file=/keys/id_ed25519 .",
        "rg --file:/proc/1/environ .",
    ):
        with pytest.raises(PermissionError, match="/keys|/proc"):
            shell_srv._gate(forbidden, workdir="/workspace")

    for outside in (
        "cat /etc/passwd",
        "cat ../outside.txt",
        "rg -f/etc/passwd .",
    ):
        with pytest.raises(PermissionError, match="outside allowed"):
            shell_srv._gate(outside, workdir="/workspace")

    assert shell_srv._gate("cat /workspace/ok.txt", workdir="/workspace") == [["cat", "/workspace/ok.txt"]]
    assert shell_srv._gate("rg foo/bar src/a.py", workdir="/workspace") == [["rg", "foo/bar", "src/a.py"]]


def test_member_mcp_allowlist_and_eis_reader_exception(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MIYORI_MEMBER_MCP_SERVERS", raising=False)
    monkeypatch.setattr(store, "DB", tmp_path / "sessions.sqlite")
    store.create_user("alice", secrets.token_urlsafe(16), role="member")

    for blocked_tool in (
        "mcp__eis__eis_update_product",
        "mcp__eis__eis_manage_media",
        "mcp__onec__onec_search",
        "mcp__custom__op",
        "mcp__files__read_file",
        "mcp__shell__run",
    ):
        assert core._is_tool_blocked(blocked_tool, "auto", set(), is_member=True) is not None

    for allowed_tool in (
        "mcp__docs__doc_read",
        "mcp__media__analyze_video",
        "mcp__comfy__gen_image",
    ):
        assert core._is_tool_blocked(allowed_tool, "auto", set(), is_member=True) is None

    assert (
        core._is_tool_blocked("mcp__comfy__comfy_status", "auto", set(), {"switch_profile": "wan"}, is_member=True)
        is not None
    )

    # Custom allowlist via env still strips admin-only host servers
    monkeypatch.setenv("MIYORI_MEMBER_MCP_SERVERS", "docs,custom,shell,ssh,files")
    assert core._is_tool_blocked("mcp__custom__op", "auto", set(), is_member=True) is None
    assert core._is_tool_blocked("mcp__shell__run", "auto", set(), is_member=True) is not None
    assert core._is_tool_blocked("mcp__files__read_file", "auto", set(), is_member=True) is not None
    monkeypatch.delenv("MIYORI_MEMBER_MCP_SERVERS", raising=False)

    # Catalog reader context allows only read-only EIS search/get for member
    reader_tok = mcp.eis_reader.set(secrets.token_hex(12))
    try:
        assert core._is_tool_blocked("mcp__eis__eis_search_products", "auto", set(), is_member=True) is None
        assert core._is_tool_blocked("mcp__eis__eis_get_product", "auto", set(), is_member=True) is None
        assert core._is_tool_blocked("mcp__eis__eis_update_product", "auto", set(), is_member=True) is not None
    finally:
        mcp.eis_reader.reset(reader_tok)

    # Defense-in-depth inside McpServer.call
    scope_tok = ctx_index.set_ctx_scope(owner="alice", allow_legacy=False)
    try:
        for srv_name, tool_name in (
            ("eis", "eis_update_product"),
            ("onec", "onec_search"),
            ("custom", "run_op"),
        ):
            srv = mcp.McpServer(name=srv_name, url="http://127.0.0.1:9999/mcp")
            with pytest.raises(mcp.McpRpcError, match="admin permission"):
                srv.call(tool_name, {})
    finally:
        ctx_index.reset_ctx_scope(scope_tok)


def test_registry_per_backend_http_args_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cat = tmp_path / "profiles.json"
    cat.write_text(
        json.dumps(
            {
                "policy": {"excluded_gpus": [1]},
                "defaults": {"backend": "llamacpp"},
                "roles": {},
                "profiles": {
                    "vllm-p": {"backend": "vllm", "port": 8043, "gpus": [0]},
                    "llama-p": {"backend": "llamacpp", "port": 8053, "gpus": [0]},
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat)
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")

    for bad_args in (
        ["--trust-remote"],
        ["--tool-parser-plug=/tmp/evil.py"],
        ["--middlewar=evil.mod"],
        ["--hos=0.0.0.0"],
        ["--worker-cls=evil.Worker"],
        ["--chat-template-file=/etc/passwd"],
        ["--webui-config-file=/etc/passwd"],
        ["--hf-repo=attacker/model"],
        ["--model-url=https://evil.example/m.gguf"],
        ["--rpc=10.0.0.1:50052"],
        ["--props"],
        ["bash"],
        ["--tool-call-parser", "../evil"],
        ["--max-num-batched-tokens"],
    ):
        with pytest.raises(registry.RegistryError, match="forbidden over HTTP|requires a value"):
            registry.upsert_profile("vllm-p", {"args": bad_args}, from_http=True)

    valid_vllm = [
        "--language-model-only",
        "--enable-prefix-caching",
        "--max-num-batched-tokens",
        "8192",
        "--enable-auto-tool-choice",
        "--tool-call-parser",
        "qwen3_coder",
        "--reasoning-parser",
        "qwen3",
    ]
    res_vllm = registry.upsert_profile("vllm-p", {"args": valid_vllm}, from_http=True)
    assert res_vllm["args"] == valid_vllm

    res_llama = registry.upsert_profile(
        "llama-p",
        {"args": ["--jinja", "--flash-attn", "on", "--ctx-size", "65536"]},
        from_http=True,
    )
    assert res_llama["args"] == ["--jinja", "--flash-attn", "on", "--ctx-size", "65536"]


def test_traceproxy_aggregator_fail_closed_auth_and_v1_passthrough(monkeypatch: pytest.MonkeyPatch) -> None:
    from traceproxy import aggregator

    up_tok = secrets.token_hex(16)
    auth_tok = secrets.token_hex(16)
    monkeypatch.setattr(aggregator, "UPSTREAMS", [{"base": "http://127.0.0.1:9444", "token": up_tok}])

    async def _fake_refresh(force: bool = False):
        aggregator._registry = {"m1": {"base": "http://127.0.0.1:9444", "token": up_tok}}
        return aggregator._registry

    monkeypatch.setattr(aggregator, "refresh_registry", _fake_refresh)
    monkeypatch.delenv("MIYORI_TA_AUTH_TOKEN", raising=False)

    cli = TestClient(aggregator.app)
    assert cli.get("/v1/models").status_code == 503
    assert cli.post("/v1/chat/completions", json={"model": "m1", "messages": []}).status_code == 503
    assert cli.get("/v1/embeddings").status_code == 503

    monkeypatch.setenv("MIYORI_TA_AUTH_TOKEN", auth_tok)
    assert cli.get("/v1/models").status_code == 401
    assert cli.get("/v1/models", headers={"Authorization": f"Bearer {secrets.token_hex(8)}"}).status_code == 401
    r_ok = cli.get("/v1/models", headers={"Authorization": f"Bearer {auth_tok}"})
    assert r_ok.status_code == 200
    assert r_ok.json()["data"][0]["id"] == "m1"

    # Non-/v1/ passthrough paths are refused even when authenticated
    for bad_path in ("/health", "/props", "/api/sessions"):
        assert cli.get(bad_path, headers={"Authorization": f"Bearer {auth_tok}"}).status_code == 404


def test_http_fetch_clamp_gzip_bomb_and_linear_html(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, int] = {}

    def _fake_guarded(url: str, max_bytes: int = 65536, **kwargs):
        seen["max_bytes"] = max_bytes
        return {
            "ok": True,
            "status": 200,
            "final_url": url,
            "content_type": "text/html; charset=utf-8",
            "text": "<html><head><script>alert(1)</script><style>body{}</style></head><body><p>Hello</p><p>World</p></body></html>",
        }

    orig_guarded = security.guarded_get
    monkeypatch.setattr(security, "guarded_get", _fake_guarded)
    res = tools.http_fetch("https://example.test", max_chars=99_999_999)
    monkeypatch.setattr(security, "guarded_get", orig_guarded)
    assert res["ok"] is True
    assert seen["max_bytes"] <= 1_048_576
    assert "alert(1)" not in res["content"]
    assert "Hello" in res["content"] and "World" in res["content"]

    # Pathological unclosed tags complete linearly without ReDoS
    t0 = time.perf_counter()
    cleaned = tools._extract_html_text("<script>" * 5000 + "safe-tail")
    assert time.perf_counter() - t0 < 1.0
    assert isinstance(cleaned, str)

    # Gzip bomb bounded via iter_raw + zlib max_length
    bomb_plain = b"A" * (5 * 1024 * 1024)
    bomb_gz = gzip.compress(bomb_plain, compresslevel=9)
    assert len(bomb_gz) < 32_768
    captured_headers: dict[str, str] = {}

    class _FakeStreamResp:
        is_redirect = False
        status_code = 200
        url = "https://93.184.216.34/bomb"
        encoding = "utf-8"
        headers = {"content-encoding": "gzip", "content-type": "text/plain"}

        def iter_raw(self):
            yield bomb_gz

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def stream(self, method, target, headers=None, extensions=None):
            captured_headers.update(headers or {})
            return _FakeStreamResp()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(security, "_destination", lambda host, port: ("93.184.216.34", False))
    monkeypatch.setattr(security.httpx, "Client", _FakeClient)
    out = security.guarded_get("https://example.test/bomb", max_bytes=4096)
    assert out["ok"] is True
    assert captured_headers.get("Accept-Encoding") == "identity"
    assert len(out["text"]) == 4096


def test_dos_limits_pdf_zip_comfy_workflows_and_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. doc_ingest PDF page cap, OCR page cap, and pixmap pixel cap
    monkeypatch.setenv("MIYORI_DOC_MAX_PAGES", "2")
    monkeypatch.setenv("MIYORI_DOC_MAX_OCR_PAGES", "1")
    scale = doc_ingest._clamped_render_scale(20_000.0, 20_000.0, default_scale=2.0)
    assert (20_000.0 * scale) * (20_000.0 * scale) <= 16_000_000.0 * 1.05

    class _FakePage:
        def __init__(self, idx: int):
            self._idx = idx
            self.images = []

        def extract_text(self) -> str:
            return f"p{self._idx}"

    class _FakeReader:
        def __init__(self, _path: str):
            self.pages = [_FakePage(i) for i in range(1, 6)]

    fake_pypdf = types.ModuleType("pypdf")
    fake_pypdf.PdfReader = _FakeReader  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pypdf", fake_pypdf)
    pdf_path = tmp_path / "big.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n")
    pages, backend = doc_ingest._extract_pdf_pages(pdf_path)
    assert backend == "pypdf"
    assert len(pages) == 2
    assert "PDF page limit reached" in pages[-1][1]

    monkeypatch.setattr(store, "DB", tmp_path / "ingest.sqlite")
    ocr_calls: list[int] = []
    monkeypatch.setattr(doc_ingest, "_extract_pdf_pages", lambda *a, **kw: ([(1, "", b"img1"), (2, "", b"img2")], "pypdf"))

    def _fake_ocr(blob: bytes, mime: str, pno: int) -> tuple[str, str]:
        ocr_calls.append(pno)
        return (f"ocr-{pno}", "fake-ocr")

    ing = doc_ingest.ingest_and_index(
        pdf_path,
        label="big.pdf",
        ocr="force",
        owner="alice",
        session_id="s-cap",
        ocr_fn=_fake_ocr,
    )
    assert ing["ok"] is True
    assert ocr_calls == [1]
    assert ing["pages_ocr"] == 1

    # 2. docs_srv ZIP bomb, XML entity bomb, and doc_read max_chars clamp
    _ensure_mcp_stub(monkeypatch)
    from miyori_mcp import docs_srv

    monkeypatch.setattr(docs_srv, "resolve_path", lambda p, must_exist=False: (tmp_path / Path(p).name).resolve())
    bomb_docx = tmp_path / "bomb.docx"
    with zipfile.ZipFile(bomb_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "X" * (12 * 1024 * 1024))
    monkeypatch.setenv("DOCS_MAX_UNCOMPRESSED_BYTES", str(1024 * 1024))
    bomb_res = json.loads(docs_srv.doc_read("bomb.docx"))
    assert bomb_res["ok"] is False
    assert "uncompressed size" in bomb_res["error"]
    monkeypatch.delenv("DOCS_MAX_UNCOMPRESSED_BYTES", raising=False)

    dtd_docx = tmp_path / "dtd.docx"
    with zipfile.ZipFile(dtd_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x "y">]><doc/>')
    dtd_res = json.loads(docs_srv.doc_read("dtd.docx"))
    assert dtd_res["ok"] is False
    assert "DTD/ENTITY" in dtd_res["error"]

    huge_txt = tmp_path / "huge.txt"
    huge_txt.write_text("Z" * (docs_srv.MAX_OUTPUT_CHARS + 5000), encoding="utf-8")
    clamped = docs_srv.doc_read("huge.txt", max_chars=999_999_999)
    assert len(clamped) <= docs_srv.MAX_OUTPUT_CHARS + 200
    assert "MAX_OUTPUT_CHARS" in clamped

    # 3. comfy_srv image/video bounds
    from miyori_mcp import comfy_srv

    assert json.loads(comfy_srv.gen_image("cat", width=8192))["ok"] is False
    assert json.loads(comfy_srv.gen_image("cat", steps=999))["ok"] is False
    assert json.loads(comfy_srv.gen_video("cat", frames=999))["ok"] is False
    assert json.loads(comfy_srv.gen_video("cat", width=4096, height=4096))["ok"] is False

    # 4. workflows step count and state size bounds
    monkeypatch.setattr(store, "DB", tmp_path / "wf.sqlite")
    with pytest.raises(ValueError, match="100 steps"):
        workflows.create_workflow("admin", "too-many", [{"name": f"s{i}"} for i in range(101)])
    with pytest.raises(ValueError, match="workflow state exceeds"):
        workflows.create_workflow("admin", "huge-state", [{"name": "s1"}], state={"blob": "a" * (300 * 1024)})


def test_preview_csp_http_fetch_risk_untrusted_mcp_attachments_and_eis_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Preview CSP blocks https: egress and sets Referrer-Policy: no-referrer
    resp = agent_app._preview_response(b"<html><body>hi</body></html>", "index.html")
    csp = resp.headers.get("Content-Security-Policy", "")
    assert "https:" not in csp
    assert "connect-src 'self' data: blob:" in csp
    assert "form-action 'none'" in csp
    assert resp.headers.get("Referrer-Policy") == "no-referrer"

    # 2. http_fetch requires approval in ask / blocked in safe_read
    assert core.classify_tool_risk("http_fetch") == "write"
    assert core._is_tool_blocked("http_fetch", "safe_read", set()) is not None

    # 3. Untrusted MCP docs & media outputs wrapped; internal EIS catalog preserved
    assert core._is_untrusted_tool("mcp__docs__doc_read") is True
    assert core._is_untrusted_tool("mcp__media__analyze_video") is True
    assert core._is_untrusted_tool("mcp__eis__eis_search_images") is True
    assert core._is_untrusted_tool("mcp__eis__eis_get_product") is False

    # 4. api_chat rejects relative member attachment escapes + payload limits + EIS reader auth_info_checked
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(store, "DB", tmp_path / "app.sqlite")
    monkeypatch.setattr(core, "WORKSPACE", ws)
    monkeypatch.setattr(tools, "WORKSPACE", ws)
    admin_pw = secrets.token_urlsafe(16)
    member_pw = secrets.token_urlsafe(16)
    monkeypatch.setattr(agent_app, "USER", "admin")
    monkeypatch.setattr(agent_app, "PASS", admin_pw)
    monkeypatch.delenv("MIYORI_EIS_READER_TOKENS", raising=False)
    store.create_user("alice", member_pw, role="member")

    cli = TestClient(agent_app.app, headers={"X-Miyori-Request": "1"})
    cli.cookies.set(agent_app.COOKIE_NAME, store.issue_auth_token("alice"))

    for bad_rel in ("users/admin/secret.pdf", "projects/admin/key.txt", "skills/sys/SKILL.md"):
        r_att = cli.post(
            "/api/chat",
            json={
                "text": "check",
                "attachments": [{"name": "x.pdf", "workspace_path": bad_rel, "rel_path": bad_rel}],
            },
        )
        assert r_att.status_code == 403

    r_big_text = cli.post("/api/chat", json={"text": "x" * 2_500_005})
    assert r_big_text.status_code == 413

    r_many_tools = cli.post("/api/chat", json={"text": "hi", "disabled_tools": [f"t{i}" for i in range(205)]})
    assert r_many_tools.status_code == 400

    r_bad_media = cli.post("/api/media/generate", json={"mode": "image", "prompt": "cat", "width": 8192})
    assert r_bad_media.status_code == 400

    r_many_v1 = cli.post(
        "/v1/chat/completions",
        auth=("admin", admin_pw),
        json={"model": "m", "messages": [{"role": "user", "content": "hi"}] * 505},
    )
    assert r_many_v1.status_code == 400

    # 5. EIS reader gate enforced on operational auth_info_checked routes
    monkeypatch.setenv("MIYORI_EIS_READER_TOKENS", json.dumps({"reader_only": secrets.token_hex(12)}))
    assert cli.get("/api/auth/me").status_code == 200
    assert cli.post("/api/projects", json={"name": "p1"}).status_code == 403
    assert cli.get("/api/fs/dirs").status_code == 403
    assert cli.post("/api/media/generate", json={"mode": "image", "prompt": "cat"}).status_code == 403
    assert cli.get("/api/mcp/status").status_code == 403


def test_fail_closed_mcp_sidecars_retrieval_chunked_gpu_workers_and_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. MCP sidecar fail-closed auth & docker-compose strict MIYORI_MCP_TOKEN
    _ensure_mcp_stub(monkeypatch)
    from miyori_mcp import common

    monkeypatch.delenv("MIYORI_MCP_TOKEN", raising=False)
    monkeypatch.delenv("MIYORI_MCP_ALLOW_UNAUTH", raising=False)

    async def _ok_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    wrapped = common.wrap_bearer_auth_asgi(_ok_app)

    async def _call(headers):
        sent = []

        async def send(msg):
            sent.append(msg)

        async def receive():
            return {"type": "http.request", "body": b""}

        await wrapped({"type": "http", "method": "POST", "headers": headers}, receive, send)
        return sent[0]["status"]

    assert asyncio.run(_call([])) == 503
    with pytest.raises(RuntimeError, match="MIYORI_MCP_TOKEN is required"):
        common.run_mcp_http(object(), host="127.0.0.1", port=9199)

    monkeypatch.setenv("MIYORI_MCP_ALLOW_UNAUTH", "1")
    assert asyncio.run(_call([])) == 200
    monkeypatch.delenv("MIYORI_MCP_ALLOW_UNAUTH", raising=False)

    compose_text = (MCP_PKG_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    assert "${MIYORI_MCP_TOKEN:-}" not in compose_text
    assert "${MIYORI_MCP_TOKEN:?set MIYORI_MCP_TOKEN in .env}" in compose_text

    # 2. Retrieval server fail-closed token + chunked body size cap
    ret_mod = _load_script("miyori_ret_v4", "config/retrieval/server.py")
    monkeypatch.delenv("MIYORI_RETRIEVAL_TOKEN", raising=False)
    monkeypatch.delenv("MIYORI_RETRIEVAL_ALLOW_UNAUTH", raising=False)
    ret_cli = TestClient(ret_mod.app)
    assert ret_cli.post("/v1/embeddings", json={"input": "hi"}).status_code == 503

    ret_tok = secrets.token_hex(16)
    monkeypatch.setenv("MIYORI_RETRIEVAL_TOKEN", ret_tok)
    monkeypatch.setattr(ret_mod, "MAX_BODY_BYTES", 128)

    def _chunk_gen():
        yield b'{"input":"'
        yield b"A" * 256
        yield b'"}'

    r_chunked = ret_cli.post(
        "/v1/embeddings",
        headers={"Authorization": f"Bearer {ret_tok}", "Content-Type": "application/json"},
        content=_chunk_gen(),
    )
    assert r_chunked.status_code == 413

    # 3. GPU workers Bearer auth + non-loopback refusal
    if "numpy" not in sys.modules:
        try:
            import numpy  # noqa: F401
        except ImportError:
            fake_np = types.ModuleType("numpy")
            fake_np.ndarray = object  # type: ignore[attr-defined]
            fake_np.float32 = float  # type: ignore[attr-defined]
            fake_np.array = lambda *a, **kw: types.SimpleNamespace(reshape=lambda *r: None)  # type: ignore[attr-defined]
            monkeypatch.setitem(sys.modules, "numpy", fake_np)
    if "PIL" not in sys.modules:
        try:
            import PIL  # noqa: F401
        except ImportError:
            fake_pil = types.ModuleType("PIL")
            fake_pil.Image = types.SimpleNamespace(MAX_IMAGE_PIXELS=0, Image=object)  # type: ignore[attr-defined]
            fake_pil.ImageOps = types.SimpleNamespace()  # type: ignore[attr-defined]
            fake_pil.UnidentifiedImageError = ValueError  # type: ignore[attr-defined]
            monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    for script_name, rel_path, tok_env in (
        ("bg_worker_v4", "bin/miyori-bg-worker.py", "MIYORI_BG_TOKEN"),
        ("sf_worker_v4", "bin/miyori-studioflow-worker.py", "MIYORI_STUDIOFLOW_TOKEN"),
    ):
        wmod = _load_script(script_name, rel_path)
        w_tok = secrets.token_hex(16)
        monkeypatch.setenv(tok_env, w_tok)
        monkeypatch.delenv("MIYORI_WORKER_REQUIRE_AUTH", raising=False)

        class _FakeHandler:
            def __init__(self, auth_header: str = ""):
                self.headers = {"Authorization": auth_header} if auth_header else {}

        assert wmod._check_worker_auth(_FakeHandler()) == (401, "Unauthorized")
        assert wmod._check_worker_auth(_FakeHandler("Bearer wrong")) == (401, "Unauthorized")
        assert wmod._check_worker_auth(_FakeHandler(f"Bearer {w_tok}")) is None

        monkeypatch.delenv(tok_env, raising=False)
        monkeypatch.delenv("MIYORI_WORKER_TOKEN", raising=False)
        monkeypatch.setenv("MIYORI_WORKER_REQUIRE_AUTH", "1")
        err_req = wmod._check_worker_auth(_FakeHandler())
        assert err_req is not None and err_req[0] == 503
        monkeypatch.delenv("MIYORI_WORKER_REQUIRE_AUTH", raising=False)

        monkeypatch.setattr(sys, "argv", [rel_path, "--host", "0.0.0.0"])
        with pytest.raises(SystemExit, match="non-loopback"):
            wmod.main()

    # 4. miyori-device.py bounded read_file + child env scrubbing
    dev_mod = _load_script("miyori_dev_v4", "bin/miyori-device.py")
    big_file = tmp_path / "big.txt"
    big_file.write_bytes(b"B" * (dev_mod.MAX_READ_BYTES + 4096))
    read_res = dev_mod.execute_command(
        tmp_path, {"action": "read_file", "params": {"path": "big.txt"}}, allow_write=False, allow_shell=False
    )
    assert read_res["ok"] is True
    assert len(read_res["result"]["content"]) == dev_mod.MAX_READ_BYTES

    monkeypatch.setenv("MIYORI_DEVICE_TOKEN", secrets.token_hex(12))
    monkeypatch.setenv("MY_CUSTOM_SAFE_VAR", "visible_ok")
    cmd = f'"{sys.executable}" -c "import os; print(os.environ.get(\'MIYORI_DEVICE_TOKEN\', \'\'), os.environ.get(\'MY_CUSTOM_SAFE_VAR\', \'\'))"'
    sh_res = dev_mod.execute_command(
        tmp_path, {"action": "run_shell", "params": {"command": cmd}}, allow_write=False, allow_shell=True
    )
    assert sh_res["ok"] is True
    assert sh_res["result"]["stdout"].strip() == "visible_ok"


def test_adversarial_review_regressions_all_10_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ensure_mcp_stub(monkeypatch)
    from miyori_mcp import comfy_srv, common, docs_srv, shell_srv

    # 1. shell_srv: legitimate flags/URLs pass; @/etc/passwd and -rf.. rejected
    monkeypatch.setattr(shell_srv, "MODE", "allow")
    monkeypatch.setenv("SHELL_ALLOW", r"^(?:rg|git|curl|rm)\s+.*$")
    monkeypatch.setenv("WORKSPACE", "/workspace")
    monkeypatch.delenv("DOCS_ROOTS", raising=False)
    assert shell_srv._gate("rg --file=sub/pat.txt .", workdir="/workspace") == [["rg", "--file=sub/pat.txt", "."]]
    assert shell_srv._gate("rg --glob=src/*.py foo", workdir="/workspace") == [["rg", "--glob=src/*.py", "foo"]]
    assert shell_srv._gate("git log --grep=foo/bar", workdir="/workspace") == [["git", "log", "--grep=foo/bar"]]
    assert shell_srv._gate("curl https://example.com/api", workdir="/workspace") == [["curl", "https://example.com/api"]]
    with pytest.raises(PermissionError, match="outside allowed"):
        shell_srv._gate("curl @/etc/passwd", workdir="/workspace")
    with pytest.raises(PermissionError, match="outside allowed"):
        shell_srv._gate("curl --data=@/etc/passwd", workdir="/workspace")
    with pytest.raises(PermissionError, match="/keys|/proc"):
        shell_srv._gate("curl file:///keys/id_ed25519", workdir="/workspace")
    with pytest.raises(PermissionError, match="outside allowed"):
        shell_srv._gate("curl file:///etc/passwd", workdir="/workspace")
    with pytest.raises(PermissionError, match="/keys|/proc|outside allowed"):
        shell_srv._gate("rm -rf..", workdir="/workspace")

    # 2. docs_srv doc_parse ZIP/XML-DTD (after >64KB padding), clip negative/huge, DOCS_MAX_PAGES
    monkeypatch.setattr(docs_srv, "resolve_path", lambda p, must_exist=False: (tmp_path / Path(p).name).resolve())
    padded_dtd_docx = tmp_path / "padded_dtd.docx"
    with zipfile.ZipFile(padded_dtd_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", (" " * 70_000) + '<!DOCTYPE foo [<!ENTITY a "b">]><doc/>')
    parsed_dtd = json.loads(docs_srv.doc_parse("padded_dtd.docx"))
    assert parsed_dtd["ok"] is False
    assert "DTD/ENTITY" in parsed_dtd["error"]

    clipped_neg = common.clip("0123456789" * 10, -10)
    assert len(clipped_neg) == 100
    clipped_big = common.clip("X" * (common.MAX_OUTPUT_CHARS + 500), 999_999_999)
    assert "MAX_OUTPUT_CHARS" in clipped_big

    # 3. _raw_file_response inline CSP + Referrer-Policy
    raw_resp = agent_app._raw_file_response(b"<html></html>", "a.html", inline=1)
    raw_csp = raw_resp.headers.get("Content-Security-Policy", "")
    assert "https:" not in raw_csp
    assert "connect-src 'self' data: blob:" in raw_csp
    assert "form-action 'none'" in raw_csp
    assert raw_resp.headers.get("Referrer-Policy") == "no-referrer"

    # 4. Uppercase MCP server name still enforces member switch_profile and sandbox
    monkeypatch.setattr(store, "DB", tmp_path / "mcp_case.sqlite")
    store.create_user("bob", secrets.token_urlsafe(16), role="member")
    scope_tok = ctx_index.set_ctx_scope(owner="bob", allow_legacy=False)
    try:
        comfy_upper = mcp.McpServer(name="Comfy", url="http://127.0.0.1:9102/mcp")
        with pytest.raises(mcp.McpRpcError, match="switch_profile requires admin"):
            comfy_upper.call("comfy_status", {"switch_profile": "wan22"})
        docs_upper = mcp.McpServer(name="Docs", url="http://127.0.0.1:9101/mcp")
        with pytest.raises(mcp.McpRpcError, match="outside member workspace sandbox"):
            docs_upper.call("doc_read", {"path": "Users/admin/secret.pdf"})
    finally:
        ctx_index.reset_ctx_scope(scope_tok)

    # 5. comfy_srv upscale_image bounds
    assert json.loads(comfy_srv.upscale_image("a.png", scale=99))["ok"] is False
    assert json.loads(comfy_srv.upscale_image("a.png", scale=0))["ok"] is False
    assert json.loads(comfy_srv.upscale_image("a.png", max_output_edge=9999))["ok"] is False

    # 6. common.run_mcp_http refuses fallback without streamable_http_app even when token is set
    monkeypatch.setenv("MIYORI_MCP_TOKEN", secrets.token_hex(16))
    monkeypatch.delenv("MIYORI_MCP_ALLOW_UNAUTH", raising=False)
    with pytest.raises(RuntimeError, match="streamable_http_app"):
        common.run_mcp_http(object(), host="127.0.0.1", port=9199)

    # 7. retrieval server Content-Length latin-1 digit returns 400, not 500
    ret_mod = _load_script("miyori_ret_v4_rev", "config/retrieval/server.py")
    ret_tok = secrets.token_hex(16)
    monkeypatch.setenv("MIYORI_RETRIEVAL_TOKEN", ret_tok)

    async def _raw_asgi_lat() -> int:
        sent: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def send(msg):
            sent.append(msg)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/v1/embeddings",
            "raw_path": b"/v1/embeddings",
            "query_string": b"",
            "headers": [
                (b"authorization", f"Bearer {ret_tok}".encode("ascii")),
                (b"content-length", b"\xb2"),
            ],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 9110),
        }
        await ret_mod.app(scope, receive, send)
        return int(sent[0]["status"])

    assert asyncio.run(_raw_asgi_lat()) == 400

    # 8. registry blocks leading -- in arg values, accepts negative numbers, re-validates on backend change
    cat = tmp_path / "reg_rev.json"
    cat.write_text(
        json.dumps(
            {
                "policy": {"excluded_gpus": [1]},
                "defaults": {"backend": "llamacpp"},
                "roles": {},
                "profiles": {
                    "p1": {"backend": "llamacpp", "port": 8055, "gpus": [0], "args": ["--jinja"]},
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat)
    monkeypatch.setattr(registry, "LOCK", tmp_path / "reg_rev.lock")
    with pytest.raises(registry.RegistryError, match="forbidden over HTTP"):
        registry.upsert_profile("p1", {"args": ["--reasoning-format", "--trust-remote-code"]}, from_http=True)
    ok_neg = registry.upsert_profile("p1", {"args": ["--seed", "-1", "--jinja"]}, from_http=True)
    assert ok_neg["args"] == ["--seed", "-1", "--jinja"]
    with pytest.raises(registry.RegistryError, match="forbidden over HTTP"):
        registry.upsert_profile("p1", {"backend": "vllm"}, from_http=True)

    # 9. app.py: /v1/models & /api/telemetry/prometheus EIS reader gate, api_chat caps & Windows attachment escapes, v1_chat image cap, video 1080p
    ws = tmp_path / "ws_rev"
    ws.mkdir()
    monkeypatch.setattr(store, "DB", tmp_path / "app_rev.sqlite")
    monkeypatch.setattr(core, "WORKSPACE", ws)
    monkeypatch.setattr(tools, "WORKSPACE", ws)
    admin_pw = secrets.token_urlsafe(16)
    monkeypatch.setattr(agent_app, "USER", "admin")
    monkeypatch.setattr(agent_app, "PASS", admin_pw)
    monkeypatch.delenv("MIYORI_EIS_READER_TOKENS", raising=False)
    store.create_user("bob", secrets.token_urlsafe(16), role="member")

    cli = TestClient(agent_app.app, headers={"X-Miyori-Request": "1"})
    cli.cookies.set(agent_app.COOKIE_NAME, store.issue_auth_token("bob"))

    assert cli.post("/api/chat", json={"text": "hi", "custom_tone": "t" * 2100}).status_code == 400
    assert cli.post(
        "/api/chat",
        json={"text": "hi", "ephemeral": True, "history": [{"role": "user", "content": "x" * 100_000}] * 6},
    ).status_code == 413
    for bad_att in ("/etc/passwd", "Users/admin/secret.pdf", "~/secret.txt"):
        assert cli.post(
            "/api/chat",
            json={"text": "hi", "attachments": [{"name": "a", "workspace_path": bad_att, "rel_path": bad_att}]},
        ).status_code == 403

    assert cli.post(
        "/api/media/generate",
        json={"mode": "video", "prompt": "cat", "width": 2048, "height": 2048},
    ).status_code == 400

    # v1_chat >16 images rejected before OOM amplification
    many_imgs = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}} for _ in range(17)]
    assert cli.post(
        "/v1/chat/completions",
        auth=("admin", admin_pw),
        json={"model": "m", "messages": [{"role": "user", "content": many_imgs}]},
    ).status_code == 400

    # EIS reader gate on /v1/models and /api/telemetry/prometheus
    monkeypatch.setenv("MIYORI_EIS_READER_TOKENS", json.dumps({"reader_only": secrets.token_hex(12)}))
    assert cli.get("/v1/models", auth=("admin", admin_pw)).status_code == 403
    assert cli.get("/api/telemetry/prometheus").status_code == 403
    monkeypatch.delenv("MIYORI_EIS_READER_TOKENS", raising=False)

    # 10. workflows state overflow fails step cleanly instead of marking completed then cancelled
    monkeypatch.setattr(store, "DB", tmp_path / "wf_rev.sqlite")
    wf = workflows.create_workflow("admin", "overflow", [{"name": "s1", "max_attempts": 1}])

    async def _overflow_exec(_step, st):
        st["huge"] = "A" * (workflows.MAX_WORKFLOW_STATE_BYTES + 1024)
        return {"ok": True}

    done_wf = asyncio.run(workflows.resume_workflow(wf["id"], _overflow_exec, include_all=True))
    assert done_wf is not None
    assert done_wf["status"] == "failed"
    assert "workflow state exceeds" in done_wf["error"]
