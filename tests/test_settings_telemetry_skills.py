"""Tests for Telemetry (JSON + Prometheus), Permissions, Skills CRUD, Ephemeral Chat & Data Controls."""
from __future__ import annotations

import asyncio
import importlib
import json

from fastapi.testclient import TestClient


def _client(monkeypatch, tmp_path) -> tuple[TestClient, object, object]:
    monkeypatch.setenv("MIYORI_USER", "tester")
    monkeypatch.setenv("MIYORI_PASS", "test-pass")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SKILLS_DIR", str(tmp_path / "workspace" / "skills"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))

    from agent import app as agent_app, core, ctx_index, skills, store, telemetry
    importlib.reload(store)
    importlib.reload(ctx_index)
    importlib.reload(skills)
    importlib.reload(core)
    importlib.reload(telemetry)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return TestClient(agent_app.app), core, store


def test_permission_modes_and_disabled_tools(monkeypatch, tmp_path):
    _, core, store = _client(monkeypatch, tmp_path)
    sid = store.new_session("qwen4-35b-a3b")

    seen_schemas: list[list[str]] = []
    emitted_tools: list[dict] = []

    async def fake_chat_safe(messages, schema, base, name, token="", max_tokens=None):
        seen_schemas.append([s["function"]["name"] for s in schema])
        if len(seen_schemas) == 1:
            # Model hallucinates write_file even though it was filtered out of schema
            return (
                "",
                "",
                [{"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": '{"path":"a.txt","content":"x"}'}}],
                {},
            )
        return "Read-only respected", "", [], {"completion_tokens": 5}

    monkeypatch.setattr(core, "_chat_stream", fake_chat_safe)

    async def emit(ev):
        if ev.get("type") == "tool_result":
            emitted_tools.append(ev)

    asyncio.run(core.run_turn(sid, "hi", emit, permission_mode="safe_read", disabled_tools=["web_search"]))
    assert seen_schemas
    first = set(seen_schemas[0])
    assert "write_file" not in first
    assert "edit_file" not in first
    assert "shell" not in first
    assert "web_search" not in first
    assert "read_file" in first
    assert emitted_tools and emitted_tools[0]["result"]["ok"] is False
    assert "safe_read" in emitted_tools[0]["result"]["error"]

    # Now verify no_shell allows write_file while blocking shell
    seen_schemas.clear()
    asyncio.run(core.run_turn(sid, "hi2", emit, permission_mode="no_shell"))
    second = set(seen_schemas[0])
    assert "write_file" in second
    assert "edit_file" in second
    assert "shell" not in second


def test_inference_opts_about_user_and_memory_toggle(monkeypatch, tmp_path):
    _, core, store = _client(monkeypatch, tmp_path)
    store.add_memory("Secret preference alpha", scope="global", owner="")
    sid = store.new_session("qwen4-35b-a3b")
    captured: list[dict] = []

    async def fake_chat(messages, schema, base, name, token="", max_tokens=None):
        opts = core._TURN_OPTS.get()
        captured.append({"system": messages[0]["content"], "opts": dict(opts)})
        return "ok", "", [], {"completion_tokens": 2}

    monkeypatch.setattr(core, "_chat_stream", fake_chat)

    async def emit(_ev):
        return None

    asyncio.run(
        core.run_turn(
            sid,
            "check",
            emit,
            about_user="Senior 1C Developer in Moscow",
            memory_enabled=False,
            temperature=0.25,
            top_p=0.82,
            cache_prompt=False,
            auto_compact_threshold=0.75,
        )
    )
    assert len(captured) == 1
    assert "Senior 1C Developer in Moscow" in captured[0]["system"]
    assert "Secret preference alpha" not in captured[0]["system"]
    assert captured[0]["opts"]["temperature"] == 0.25
    assert captured[0]["opts"]["top_p"] == 0.82
    assert captured[0]["opts"]["cache_prompt"] is False
    assert captured[0]["opts"]["auto_compact_threshold"] == 0.75


def test_ephemeral_chat_writes_nothing(monkeypatch, tmp_path):
    client, core, store = _client(monkeypatch, tmp_path)
    auth = ("tester", "test-pass")
    hdr = {"X-Miyori-Request": "1"}

    captured_msgs: list[list[dict]] = []

    async def fake_chat(messages, schema, base, name, token="", max_tokens=None):
        captured_msgs.append(messages)
        return "Ephemeral reply", "", [], {"prompt_tokens": 10, "completion_tokens": 3}

    monkeypatch.setattr(core, "_chat_stream", fake_chat)

    r = client.post(
        "/api/chat",
        auth=auth,
        headers=hdr,
        json={
            "text": "Private question",
            "ephemeral": True,
            "history": [{"role": "user", "content": "Previous incognito turn"}],
        },
    )
    assert r.status_code == 200
    assert "Ephemeral reply" in r.text
    assert store.sessions() == []
    assert any("Previous incognito turn" in str(m.get("content")) for m in captured_msgs[0])


def test_skills_crud_and_path_traversal(monkeypatch, tmp_path):
    client, _, _ = _client(monkeypatch, tmp_path)
    auth = ("tester", "test-pass")
    hdr = {"X-Miyori-Request": "1"}

    r_create = client.post(
        "/api/skills",
        auth=auth,
        headers=hdr,
        json={
            "name": "1c-odata-audit",
            "description": "Audit 1C OData entities safely",
            "body": "# 1C OData Audit\n1. Read metadata first.",
        },
    )
    assert r_create.status_code == 200
    assert r_create.json()["skill"]["slug"] == "1c-odata-audit"

    r_list = client.get("/api/skills", auth=auth, headers=hdr)
    assert r_list.status_code == 200
    names = [s["name"] for s in r_list.json()["skills"]]
    assert "1c-odata-audit" in names

    r_bad = client.post(
        "/api/skills",
        auth=auth,
        headers=hdr,
        json={"name": "../escape", "description": "x", "body": "hack"},
    )
    # normalized slug removes ../ -> 'escape', empty after stripping would fail
    r_empty = client.post(
        "/api/skills",
        auth=auth,
        headers=hdr,
        json={"name": "!!!", "description": "x", "body": "hack"},
    )
    assert r_empty.status_code == 400

    r_del = client.delete("/api/skills/1c-odata-audit", auth=auth, headers=hdr)
    assert r_del.status_code == 200
    assert "1c-odata-audit" not in [s["name"] for s in client.get("/api/skills", auth=auth, headers=hdr).json()["skills"]]


def test_tools_telemetry_export_and_bulk_delete_isolation(monkeypatch, tmp_path):
    client, _, store = _client(monkeypatch, tmp_path)
    admin_auth = ("tester", "test-pass")
    hdr = {"X-Miyori-Request": "1"}

    # Create a second user so bulk delete isolation is strictly verified
    ru = client.post(
        "/api/users",
        auth=admin_auth,
        headers=hdr,
        json={"username": "alice", "password": "alice-pass-long", "display_name": "Alice"},
    )
    assert ru.status_code == 200
    alice_auth = ("alice", "alice-pass-long")

    s_admin = store.new_session("qwen4", title="Admin chat", owner="tester")
    s_alice = store.new_session("qwen4", title="Alice chat", owner="alice")
    store.append(s_alice, "user", "Hello from Alice")

    # Tools catalog
    rt = client.get("/api/tools", auth=admin_auth, headers=hdr)
    assert rt.status_code == 200
    tool_names = {t["name"] for t in rt.json()["tools"]}
    assert {"shell", "read_file", "write_file", "ctx_search"} <= tool_names

    # Telemetry JSON + Prometheus (supports Bearer MIYORI_PASS)
    rtelem = client.get("/api/telemetry", auth=admin_auth, headers=hdr)
    assert rtelem.status_code == 200
    tdata = rtelem.json()
    assert "engine" in tdata and "system" in tdata and "ctx_vault" in tdata

    rprom = client.get("/api/telemetry/prometheus", headers={"Authorization": "Bearer test-pass"})
    assert rprom.status_code == 200
    assert "miyori_engine_decode_tps" in rprom.text
    assert "miyori_ctx_vault_saved_bytes" in rprom.text

    # Account JSON export
    rexp = client.get("/api/account/export", auth=alice_auth, headers=hdr)
    assert rexp.status_code == 200
    exp_json = json.loads(rexp.text)
    assert exp_json["username"] == "alice"
    assert len(exp_json["sessions"]) == 1
    assert exp_json["sessions"][0]["id"] == s_alice

    # Confirm check + isolated bulk delete
    assert client.delete("/api/sessions", auth=alice_auth, headers=hdr).status_code == 400
    rdel = client.delete("/api/sessions?confirm=1", auth=alice_auth, headers=hdr)
    assert rdel.status_code == 200
    assert rdel.json()["deleted"] == 1
    assert store.get_session(s_alice) is None
    assert store.get_session(s_admin) is not None  # Admin's session untouched!

    # Context stats & purge
    assert client.get("/api/ctx-stats", auth=alice_auth, headers=hdr).status_code == 200
    assert client.delete("/api/ctx-index", auth=alice_auth, headers=hdr).status_code == 200
