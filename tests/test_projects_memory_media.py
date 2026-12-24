"""Tests for Projects, Explicit Memory, Tone presets, manual /compact, and safe Media routes."""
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
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))

    from agent import app as agent_app, core, store
    importlib.reload(store)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return TestClient(agent_app.app), core, store


def test_projects_and_memories_crud_and_prompt_injection(monkeypatch, tmp_path):
    client, core, store = _client(monkeypatch, tmp_path)
    auth = ("tester", "test-pass")
    hdr = {"X-Miyori-Request": "1"}

    # Create project
    rp = client.post("/api/projects", auth=auth, headers=hdr, json={
        "name": "1C Warehouse", "description": "UT 11.5",
        "instructions": "Always cite OData entity names.", "tone": "business_1c",
    })
    assert rp.status_code == 200
    proj = rp.json()["project"]
    pid = proj["id"]
    assert proj["name"] == "1C Warehouse"

    # Patch project
    rpatch = client.patch(f"/api/projects/{pid}", auth=auth, headers=hdr, json={"tone": "technical"})
    assert rpatch.status_code == 200
    assert rpatch.json()["project"]["tone"] == "technical"

    # Add memories (global + project-scoped + disabled)
    m1 = client.post("/api/memories", auth=auth, headers=hdr, json={"content": "User prefers Russian UI.", "scope": "global"}).json()["memory"]
    m2 = client.post("/api/memories", auth=auth, headers=hdr, json={"content": "Never write to 1C production.", "scope": pid}).json()["memory"]
    m3 = client.post("/api/memories", auth=auth, headers=hdr, json={"content": "Hidden note", "scope": "global"}).json()["memory"]
    client.patch(f"/api/memories/{m3['id']}", auth=auth, headers=hdr, json={"enabled": False})

    captured: list[dict] = []

    async def fake_chat(messages, schema, base, name, token="", max_tokens=None):
        captured.append({"messages": messages})
        return "Done", "", [], {"prompt_tokens": 200, "completion_tokens": 10}

    monkeypatch.setattr(core, "_chat_stream", fake_chat)

    sid = store.new_session("qwen4-35b-a3b", project_id=pid, tone="technical")
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "hello", emit, "qwen4-35b-a3b", custom_tone="Keep commands copy-pasteable"))

    sys_txt = captured[0]["messages"][0]["content"]
    assert "Always cite OData entity names." in sys_txt
    assert "User prefers Russian UI." in sys_txt
    assert "Never write to 1C production." in sys_txt
    assert "Hidden note" not in sys_txt
    assert "engineering precision" in sys_txt
    assert "Keep commands copy-pasteable" in sys_txt

    mem_evs = [e for e in events if e.get("type") == "memory_report"]
    assert len(mem_evs) == 1 and mem_evs[0]["count"] == 2
    assert any(e.get("type") == "done" and "tok_s" in e for e in events)

    # Delete project unlinks sessions instead of deleting them
    assert client.delete(f"/api/projects/{pid}", auth=auth, headers=hdr).status_code == 200
    assert store.get_session(sid)["project_id"] == ""


def test_studio_gallery_excludes_inputs_and_prefers_classified_upscale(monkeypatch, tmp_path):
    client, _, _ = _client(monkeypatch, tmp_path)
    auth = ("tester", "test-pass")
    media_dir = tmp_path / "workspace" / "media"
    media_dir.mkdir(parents=True)
    files = {
        "upload_1798013065220_abcd12.png": b"source",
        "1798013065_89abcd_uploaded.mp4": b"upload",
        "upload_1798013065220_abcd12_pulse2x_x2.png": b"scaled",
        "mcp_comfy_1798013066_12345.png": b"scaled",
        "mcp_comfy_gen_image_1798013066_56789.png": b"image2",
        "studio2k_catalog_kandinsky_hybrid_a1b2c3.png": b"studio-result",
        "minimax-h3_generated.mp4": b"movie",
        "mcp_comfy_1798013067_12345.png": b"old",
    }
    for name, blob in files.items():
        (media_dir / name).write_bytes(blob)

    response = client.get("/api/media?results_only=true", auth=auth)
    assert response.status_code == 200
    results = {item["result_type"]: item for item in response.json()["items"]}
    assert len(response.json()["items"]) == len(results) == 5
    assert results["upscale"]["name"] == "upload_1798013065220_abcd12_pulse2x_x2.png"
    assert set(results) == {"upscale", "image", "studio2k", "video", "legacy"}
    for item in results.values():
        assert client.get("/" + item["url"], auth=auth).content == files[item["name"]]
    assert len(client.get("/api/media", auth=auth).json()["items"]) == len(files)


def test_manual_compact_and_media_safety(monkeypatch, tmp_path):
    client, core, store = _client(monkeypatch, tmp_path)
    auth = ("tester", "test-pass")
    hdr = {"X-Miyori-Request": "1"}

    sid = store.new_session("qwen4-35b-a3b")
    for i in range(8):
        store.append(sid, "user" if i % 2 == 0 else "assistant", f"turn-{i}")

    async def fake_chat(messages, schema, base, name, token="", max_tokens=None):
        return "Summarized turns 0..3.", "", [], {}

    monkeypatch.setattr(core, "_chat_stream", fake_chat)
    rc = client.post(f"/api/sessions/{sid}/compact", auth=auth, headers=hdr)
    assert rc.status_code == 200
    data = rc.json()
    assert data["compacted"] is True and data["before"] == 8 and data["after"] == 5
    msgs = store.messages(sid)
    assert msgs[0]["content"].startswith("[Manual /compact checkpoint]")

    # Media listing + path traversal guard
    media_dir = tmp_path / "workspace" / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    (media_dir / "render_01.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "secret.txt").write_text("do-not-leak", encoding="utf-8")

    rl = client.get("/api/media", auth=auth)
    assert rl.status_code == 200
    assert [i["name"] for i in rl.json()["items"]] == ["render_01.png"]

    rf = client.get("/api/media/file/render_01.png", auth=auth)
    assert rf.status_code == 200 and rf.content.startswith(b"\x89PNG")

    r_trav = client.get("/api/media/file/..%2F..%2Fsecret.txt", auth=auth)
    assert r_trav.status_code == 404

    r_gen = client.post("/api/media/generate", auth=auth, headers=hdr, json={"prompt": "studio chair"})
    assert r_gen.status_code == 503

    # Upscale normalizes gallery URL ('api/media/file/...') & promotes FastMCP fail() JSON to 502.
    captured_calls: list[tuple[str, dict]] = []

    def fake_upscale(**kwargs):
        captured_calls.append(("upscale_image", kwargs))
        return {"ok": True, "content": json.dumps({"ok": False, "error": "mock upscaler error"})}

    monkeypatch.setitem(core.tools.REGISTRY, "mcp__comfy__upscale_image", fake_upscale)
    monkeypatch.setattr(core, "_mcp_ready", True)
    r_up = client.post(
        "/api/media/generate",
        auth=auth,
        headers=hdr,
        json={"mode": "upscale", "source_image": "api/media/file/render_01.png", "model": "pulse2x", "scale": 2},
    )
    assert r_up.status_code == 502
    assert captured_calls == [("upscale_image", {"path": "media/render_01.png", "model": "pulse2x", "scale": 2})]
    assert r_up.json()["ok"] is False

    # Base64 data URI is saved into user media dir and forwarded as relative media/... path.
    r_b64 = client.post(
        "/api/media/generate",
        auth=auth,
        headers=hdr,
        json={"mode": "upscale", "source_image": "data:image/png;base64,iVBORw0KGgo=", "model": "pulse2x", "scale": 4},
    )
    assert r_b64.status_code == 502
    assert captured_calls[-1][1]["path"].startswith("media/upload_")


def test_workspace_upload_video_and_doc_chat_attachments(monkeypatch, tmp_path):
    client, core, store = _client(monkeypatch, tmp_path)
    auth = ("tester", "test-pass")
    hdr = {"X-Miyori-Request": "1"}

    r_vid = client.post(
        "/api/workspace/upload?name=sample%20clip.mp4",
        auth=auth,
        headers={**hdr, "Content-Type": "video/mp4"},
        content=b"\x00\x00\x00\x18ftypmp42video-bytes",
    )
    assert r_vid.status_code == 200
    vid_att = r_vid.json()
    assert vid_att["kind"] == "video"
    assert vid_att["workspace_path"].startswith("media/")
    assert vid_att["preview_url"].startswith("/agent/api/media/file/")

    r_doc = client.post(
        "/api/workspace/upload?name=report.pdf",
        auth=auth,
        headers={**hdr, "Content-Type": "application/pdf"},
        content=b"%PDF-1.4 fake pdf",
    )
    assert r_doc.status_code == 200
    doc_att = r_doc.json()
    assert doc_att["kind"] == "document"
    assert doc_att["workspace_path"].startswith("uploads/")

    seen: list[dict] = []

    async def fake_run_turn(session_id, text, emit, *args, **kwargs):
        seen.append({
            "session_id": session_id,
            "text": text,
            "user_content": kwargs.get("user_content"),
            "user_extra": kwargs.get("user_extra"),
        })
        await emit({"type": "assistant", "text": "Analyzed"})
        await emit({"type": "done", "text": "Analyzed", "wall_s": 0.1, "usage": {}, "tok_s": 10.0})

    monkeypatch.setattr(core, "run_turn", fake_run_turn)
    r_chat = client.post(
        "/api/chat",
        auth=auth,
        headers=hdr,
        json={"text": "", "attachments": [vid_att, doc_att]},
    )
    assert r_chat.status_code == 200
    assert len(seen) == 1
    assert "mcp__media__analyze_video" in seen[0]["user_content"]
    assert "mcp__docs__doc_read" in seen[0]["user_content"]
    assert len(seen[0]["user_extra"]["attachments"]) == 2
