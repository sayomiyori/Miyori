"""Tests for Slice 5: Phase 7 (`ctx_chunk_meta` citations & `memories.category`) and Phase 10 (`variants: 1..4`)."""
from __future__ import annotations

import base64
import importlib
import json
from pathlib import Path
import sqlite3
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from fastapi.testclient import TestClient


def _load_comfy_srv(monkeypatch, workspace: Path, out_dir: Path, wf_dir: Path):
    monkeypatch.setenv("WORKSPACE", str(workspace))
    monkeypatch.setenv("COMFY_OUTPUT_DIR", str(out_dir))
    monkeypatch.setenv("COMFY_WORKFLOW_DIR", str(wf_dir))

    class _FakeImage:
        def __init__(self, data: bytes, format: str = "png") -> None:
            self.data = data
            self.format = format

    class _FakeFastMCP:
        def __init__(self, name: str, **kwargs) -> None:
            self.name = name

        def tool(self):
            return lambda fn: fn

        def run(self, **kwargs) -> None:
            return None

    mcp_mod = types.ModuleType("mcp")
    srv_mod = types.ModuleType("mcp.server")
    fast_mod = types.ModuleType("mcp.server.fastmcp")
    fast_mod.FastMCP = _FakeFastMCP  # type: ignore[attr-defined]
    fast_mod.Image = _FakeImage  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", mcp_mod)
    monkeypatch.setitem(sys.modules, "mcp.server", srv_mod)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fast_mod)
    pkg_root = Path(__file__).resolve().parents[1] / "config" / "mcp"
    monkeypatch.syspath_prepend(str(pkg_root))
    sys.modules.pop("miyori_mcp.comfy_srv", None)
    sys.modules.pop("miyori_mcp.common", None)
    mod = importlib.import_module("miyori_mcp.comfy_srv")
    monkeypatch.setattr(mod, "OUT_DIR", out_dir)
    monkeypatch.setattr(mod, "DEFAULT_WORKSPACE", workspace)
    monkeypatch.setattr(mod, "WORKFLOW_DIR", wf_dir)
    return mod


def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    monkeypatch.delenv("MIYORI_EMBED_BASE", raising=False)
    monkeypatch.delenv("MIYORI_RERANK_BASE", raising=False)
    monkeypatch.delenv("MIYORI_QDRANT_URL", raising=False)

    from agent import app as agent_app, core, ctx_index, store, tools

    importlib.reload(store)
    importlib.reload(ctx_index)
    importlib.reload(tools)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return agent_app, core, ctx_index, store, tools


def test_ctx_chunk_meta_citations_and_legacy_fallback(monkeypatch, tmp_path):
    _, _, ctx_index, store, _ = _setup(monkeypatch, tmp_path)

    doc = (
        "--- Page 1 ---\n"
        "alpha line\n"
        "beta invoice rule\n\n"
        "--- Page 2 ---\n"
        + ("padding sentence for multi chunk splitting.\n" * 60)
        + "gamma target line 1C database\n"
    )
    meta = ctx_index.index_text(doc, label="spec.md", session_id="s1", owner="admin")
    assert meta["ok"] is True
    assert meta["chunks"] >= 2

    res = ctx_index.search("gamma invoice", session_id="s1", owner="admin", limit=5)
    assert res["ok"] is True
    assert res["count"] >= 1
    first = res["hits"][0]
    assert first["line_start"] >= 1
    assert first["line_end"] >= first["line_start"]
    assert first["page"] in (1, 2)
    assert ":p." in first["citation"] and ":L" in first["citation"]

    # Legacy FTS row without ctx_chunk_meta still works gracefully without crashing
    con = sqlite3.connect(store.DB)
    con.execute(
        "INSERT INTO ctx_fts(source_id, chunk_idx, session_id, owner, label, body) VALUES(?,?,?,?,?,?)",
        ("legacy_src", 0, "s1", "admin", "legacy.txt", "legacyorphan keyword match"),
    )
    con.commit()
    con.close()

    leg = ctx_index.search("legacyorphan", session_id="s1", owner="admin")
    assert leg["count"] == 1
    assert leg["hits"][0]["line_start"] is None
    assert leg["hits"][0]["citation"] == "legacy.txt"


def test_memories_category_migration_crud_and_filter(monkeypatch, tmp_path):
    db_file = tmp_path / "sessions.sqlite"
    con = sqlite3.connect(db_file)
    con.execute(
        "CREATE TABLE memories(id TEXT PRIMARY KEY, scope TEXT NOT NULL DEFAULT 'global', "
        "content TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, "
        "owner TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL)"
    )
    con.execute(
        "INSERT INTO memories(id, scope, content, enabled, owner, created, updated) VALUES(?,?,?,?,?,?,?)",
        ("mem_old", "global", "legacy row", 1, "admin", 1.0, 1.0),
    )
    con.commit()
    con.close()

    agent_app, _, _, _, _ = _setup(monkeypatch, tmp_path)
    cli = TestClient(agent_app.app)
    hdr = {"X-Miyori-Request": "1"}
    assert cli.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"}).status_code == 200

    # Legacy row received default 'general' category
    all_items = cli.get("/api/memories").json()["memories"]
    assert any(m["id"] == "mem_old" and m["category"] == "general" for m in all_items)

    # Create typed memories & filter by category
    r1 = cli.post("/api/memories", headers=hdr, json={"content": "Use Russian in UI", "scope": "global", "category": "profile"})
    assert r1.status_code == 200
    assert r1.json()["memory"]["category"] == "profile"

    r2 = cli.post("/api/memories", headers=hdr, json={"content": "Run pytest after edits", "scope": "global", "category": "procedural"})
    assert r2.status_code == 200
    assert r2.json()["memory"]["category"] == "procedural"

    proc_only = cli.get("/api/memories?category=procedural").json()["memories"]
    assert [m["id"] for m in proc_only] == [r2.json()["memory"]["id"]]

    r_patch = cli.patch(f"/api/memories/{r1.json()['memory']['id']}", headers=hdr, json={"category": "project"})
    assert r_patch.status_code == 200
    assert r_patch.json()["memory"]["category"] == "project"


def test_comfy_gen_image_variants_and_media_api(monkeypatch, tmp_path):
    agent_app, core, _, _, _ = _setup(monkeypatch, tmp_path)

    comfy_srv = _load_comfy_srv(
        monkeypatch,
        tmp_path / "workspace",
        tmp_path / "out",
        tmp_path / "wf",
    )

    seen_seeds: list[int] = []
    png_1x1 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
    )

    class RouterHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            body = json.dumps({"active_profile": "flux2-klein", "backends": {}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            seen_seeds.append(int(payload.get("seed") or 0))
            body = json.dumps({"b64_json": base64.b64encode(png_1x1).decode("ascii")}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), RouterHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(comfy_srv, "COMFY_URL", f"http://127.0.0.1:{srv.server_port}")
        imgs = comfy_srv.gen_image(prompt="studio mug", seed=100, variants=8)  # clamps >4 -> 4
        assert isinstance(imgs, list) and len(imgs) == 4
        assert seen_seeds == [100, 101, 102, 103]

        seen_seeds.clear()
        monkeypatch.setattr(comfy_srv, "Image", None)
        res = json.loads(comfy_srv.gen_image(prompt="studio mug", seed=200, variants=2))
        assert res["ok"] is True
        assert res["count"] == 2
        assert len(res["files"]) == 2
        assert seen_seeds == [200, 201]
    finally:
        srv.shutdown()
        srv.server_close()

    # /api/media/generate forwards clamped variants (1..4) to mcp__comfy__gen_image
    called_args: list[dict[str, Any]] = []

    def fake_gen_image(**kwargs):
        called_args.append(kwargs)
        return {"ok": True, "content": json.dumps({"ok": True, "count": kwargs.get("variants", 1)})}

    monkeypatch.setitem(core.tools.REGISTRY, "mcp__comfy__gen_image", fake_gen_image)
    cli = TestClient(agent_app.app)
    hdr = {"X-Miyori-Request": "1"}
    assert cli.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"}).status_code == 200
    r_gen = cli.post(
        "/api/media/generate",
        headers=hdr,
        json={"mode": "image", "prompt": "ceramic vase", "variants": 3},
    )
    assert r_gen.status_code == 200
    assert called_args and called_args[0]["variants"] == 3
