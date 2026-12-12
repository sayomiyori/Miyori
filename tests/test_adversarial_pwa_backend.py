"""Adversarial backend tests for image persistence without SQLite bloat & connection safety."""
from __future__ import annotations

import base64
import importlib

from fastapi.testclient import TestClient

PNG_1X1 = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _client(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_USER", "tester")
    monkeypatch.setenv("MIYORI_PASS", "test-pass")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))

    from agent import app as agent_app, core, store
    importlib.reload(store)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return TestClient(agent_app.app), core, store


def test_chat_persists_user_images_on_disk_and_serves_media_route(monkeypatch, tmp_path):
    client, core, store = _client(monkeypatch, tmp_path)
    auth = ("tester", "test-pass")
    hdr = {"X-Miyori-Request": "1"}

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        return "Image received cleanly.", "", [], {"prompt_tokens": 120, "completion_tokens": 6}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)

    with client.stream(
        "POST",
        "/api/chat",
        auth=auth,
        headers=hdr,
        json={"text": "Inspect this upload", "images": [PNG_1X1, "data:image/png;base64,NOT_BASE64"]},
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())

    assert "Image received cleanly." in body

    sessions = store.sessions()
    assert len(sessions) == 1
    sid = sessions[0]["id"]
    msgs = store.messages(sid)
    user_msg = next(m for m in msgs if m["role"] == "user")
    saved_paths = user_msg["extra"].get("images") or []
    assert len(saved_paths) == 1
    assert saved_paths[0].startswith("api/media/file/upload_")
    assert "data:image" not in str(user_msg)

    fname = saved_paths[0].split("/")[-1]
    file_resp = client.get(f"/api/media/file/{fname}", auth=auth)
    assert file_resp.status_code == 200
    assert file_resp.content == base64.b64decode(PNG_1X1.split(",", 1)[1])


def test_store_context_manager_cleanup(monkeypatch, tmp_path):
    _, _, store = _client(monkeypatch, tmp_path)
    sid = store.new_session("qwen-test")
    assert store.get_session(sid) is not None
    assert store.update_memory("mem_missing", content="noop") is None
    store.drop(sid)
    assert store.get_session(sid) is None
