"""Tests for SQLite FTS5 BM25 Context Vault, per-user isolation, and bulky tool externalization."""
from __future__ import annotations

import asyncio
import importlib
import json

from fastapi.testclient import TestClient


def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))

    from agent import app as agent_app, core, ctx_index, store, tools
    importlib.reload(store)
    importlib.reload(ctx_index)
    importlib.reload(tools)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return agent_app, core, ctx_index, store, tools


def test_ctx_index_bm25_russian_punctuation_and_user_isolation(monkeypatch, tmp_path):
    agent_app, _, ctx_index, store, _ = _setup(monkeypatch, tmp_path)

    # Index 35 KB mixed Russian + 1C + CLI flags payload for ivan
    noise = "Обычная строка лога без совпадения.\n" * 600
    needle = "## Ошибка 1С:Предприятие\nПодключение OData `--vision --quant kv=seal2` код_заказа=ORD-9941\n"
    full_doc = noise + needle + noise

    res = ctx_index.index_text(full_doc, label="server_1c.log", session_id="s_ivan", owner="ivan", context_bytes=600)
    assert res["ok"] is True
    assert res["chunks"] >= 5

    # Punctuation-heavy query safely tokenizes & ranks needle top
    hits = ctx_index.search("1C:Предприятие ORD-9941 --vision", session_id="s_ivan", owner="ivan")
    assert hits["count"] >= 1
    assert "ORD-9941" in hits["hits"][0]["snippet"]

    st = ctx_index.stats(session_id="s_ivan", owner="ivan")
    assert st["saved_pct"] > 90.0

    # Strict isolation: anna must see 0 hits and 0 bytes from ivan's vault
    assert ctx_index.search("ORD-9941", session_id="s_ivan", owner="anna")["count"] == 0
    assert ctx_index.stats(session_id="s_ivan", owner="anna")["sources"] == 0

    # HTTP /api/sessions/{sid}/ctx-stats enforces ownership (anna -> 404 on ivan's session)
    store.create_user("ivan", "pass-1")
    store.create_user("anna", "pass-2")
    hdr = {"X-Miyori-Request": "1"}
    sid_ivan = store.new_session("qwen", owner="ivan")
    ctx_index.index_text(full_doc, label="s_log", session_id=sid_ivan, owner="ivan", context_bytes=500)

    c_ivan = TestClient(agent_app.app)
    c_anna = TestClient(agent_app.app)
    assert c_ivan.post("/api/auth/login", headers=hdr, json={"username": "ivan", "password": "pass-1"}).status_code == 200
    assert c_anna.post("/api/auth/login", headers=hdr, json={"username": "anna", "password": "pass-2"}).status_code == 200

    assert c_ivan.get(f"/api/sessions/{sid_ivan}/ctx-stats").json()["sources"] == 1
    assert c_anna.get(f"/api/sessions/{sid_ivan}/ctx-stats").status_code == 404


def test_run_turn_externalizes_bulky_tool_output_into_fts5(monkeypatch, tmp_path):
    _, core, ctx_index, store, tools = _setup(monkeypatch, tmp_path)

    middle_marker = "NEEDLE_MIDDLE_SEPIA_9102"
    big_blob = ("line padding item.\n" * 800) + f"\n{middle_marker}\n" + ("tail line.\n" * 800)
    assert len(big_blob) > 20000

    monkeypatch.setattr(tools, "REGISTRY", {**tools.REGISTRY, "big_dump": lambda: {"ok": True, "dump": big_blob}})
    tools.SCHEMA = [*tools.SCHEMA, {"type": "function", "function": {"name": "big_dump", "description": "dump", "parameters": {"type": "object", "properties": {}}}}]

    round_num = 0
    seen_tool_payloads: list[str] = []

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        nonlocal round_num
        round_num += 1
        if round_num == 1:
            return "", "", [{"id": "c1", "type": "function", "function": {"name": "big_dump", "arguments": "{}"}}], {}
        if round_num == 2:
            tool_msg = next(m for m in messages if m.get("role") == "tool")
            seen_tool_payloads.append(tool_msg["content"])
            # Extract source_id and query via ctx_search
            return "", "", [{
                "id": "c2",
                "type": "function",
                "function": {"name": "ctx_search", "arguments": json.dumps({"query": "NEEDLE_MIDDLE_SEPIA_9102"})},
            }], {}
        tool_search = messages[-1]["content"]
        return f"Recovered needle from FTS5: {middle_marker in tool_search}", "", [], {"total_tokens": 50}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)

    sid = store.new_session("qwen4-35b-a3b", owner="admin")
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Dump and inspect", emit, model="qwen4-35b-a3b", owner="admin", admin_user="admin"))

    # Omitted middle was externalized to FTS5 and NOT dumped raw into prompt history
    assert middle_marker not in seen_tool_payloads[0]
    assert "Context Vault FTS5" in seen_tool_payloads[0]
    assert any(e.get("type") == "done" and "Recovered needle from FTS5: True" in e.get("text", "") for e in events)
