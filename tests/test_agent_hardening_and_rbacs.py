"""Tests for agent brute-force rate limiting, member RBAC, compaction tenant isolation,
persisted media image re-hydration, and chunk-split SSE tool-call recovery."""
from __future__ import annotations

import asyncio
import base64
import importlib
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest


def _setup_agent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    (tmp_path / "workspace").mkdir(parents=True, exist_ok=True)
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    (models_dir / "profiles.json").write_text(
        json.dumps({
            "roles": {"agent": "mock-local", "chat": "mock-local", "media": "mock-local"},
            "profiles": {
                "mock-local": {
                    "backend": "seppia",
                    "port": 18003,
                    "gpus": [0],
                    "context": {"default": 524288, "max": 524288},
                }
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("MIYORI_MODELS_FILE", str(models_dir / "profiles.json"))

    from agent import app as agent_app, core, ctx_index, providers, security, store, tools

    importlib.reload(store)
    importlib.reload(ctx_index)
    importlib.reload(tools)
    importlib.reload(providers)
    importlib.reload(core)
    importlib.reload(agent_app)
    security.auth_limiter.reset()
    return agent_app, core, store, security, tools


def test_login_rate_limiter_triggers_429_and_resets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIYORI_AUTH_MAX_FAILURES", "3")
    monkeypatch.setenv("MIYORI_AUTH_WINDOW_S", "60")
    agent_app, _, _, security, _ = _setup_agent(monkeypatch, tmp_path)
    try:
        cli = TestClient(agent_app.app)
        hdr = {"X-Miyori-Request": "1"}
        for _ in range(3):
            r = cli.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "wrong"})
            assert r.status_code == 401
        r4 = cli.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "wrong"})
        assert r4.status_code == 429
        assert "Retry-After" in r4.headers

        security.auth_limiter.reset()
        ok = cli.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"})
        assert ok.status_code == 200
    finally:
        security.auth_limiter.reset()


def test_member_rbac_blocks_global_mutations_and_host_fs_escape(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent_app, _, store, security, _ = _setup_agent(monkeypatch, tmp_path)
    try:
        store.create_user("alice", "alice-pass-123", role="member")
        cli = TestClient(agent_app.app)
        hdr = {"X-Miyori-Request": "1"}
        alice = ("alice", "alice-pass-123")

        # Global provider, skill, and model mutations are admin-only
        assert cli.post("/api/providers", auth=alice, headers=hdr, json={
            "kind": "openai", "label": "hijack", "base": "https://api.openai.com/v1", "api_key": "sk-test",
        }).status_code == 403
        assert cli.delete("/api/providers/p1", auth=alice, headers=hdr).status_code == 403
        assert cli.post("/api/providers/orchestrator", auth=alice, headers=hdr, json={
            "model": "api:p1:gpt-5.4", "enabled": True,
        }).status_code == 403
        assert cli.post("/api/skills", auth=alice, headers=hdr, json={
            "name": "evil", "description": "x", "body": "do evil",
        }).status_code == 403
        assert cli.post("/api/models/stop", auth=alice, headers=hdr, json={"model": "mock-local"}).status_code == 403

        # Read-only model listing remains allowed
        assert cli.get("/api/models", auth=alice).status_code == 200

        # Member cannot browse outside sandbox or create remote SSH projects
        outside = tmp_path / "outside_host"
        outside.mkdir(parents=True, exist_ok=True)
        assert cli.get("/api/fs/dirs", auth=alice, params={"path": str(outside)}).status_code == 403
        assert cli.get("/api/fs/dirs", auth=alice, params={"kind": "remote"}).status_code == 403
        assert cli.post("/api/projects", auth=alice, headers=hdr, json={
            "name": "Remote SSH", "kind": "remote", "ssh_host": "hardpro-llm",
        }).status_code == 403
        assert cli.post("/api/projects", auth=alice, headers=hdr, json={
            "name": "Escape Host", "kind": "local", "workspace_path": str(outside),
        }).status_code == 403

        # Default local project inside member's own sandbox is allowed
        ok_proj = cli.post("/api/projects", auth=alice, headers=hdr, json={"name": "Alice Repo"})
        assert ok_proj.status_code == 200
        wpath = Path(ok_proj.json()["project"]["workspace_path"]).resolve()
        assert (tmp_path / "workspace" / "projects" / "alice").resolve() in wpath.parents
    finally:
        security.auth_limiter.reset()


def test_compaction_memory_preserves_member_owner_isolation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, core, store, security, _ = _setup_agent(monkeypatch, tmp_path)
    try:
        sid = store.new_session("mock-local", owner="alice")
        for i in range(6):
            store.append(sid, "user", f"alice secret step {i}")
            store.append(sid, "assistant", f"alice reply {i}")

        async def _fake_chat_stream(*args, **kwargs):
            return (
                "## Goal & Constraints\nA\n## Verified Decisions & Why\nB\n"
                "## Files, Commands & IDs\nC\n## Errors & Fixes\nD\n## Active Work & Next Steps\nE\n"
                "<durable_memories>\n- Alice prefers PostgreSQL 16\n</durable_memories>",
                "",
                [],
                {},
            )

        monkeypatch.setattr(core, "_chat_stream", _fake_chat_stream)
        res = asyncio.run(core.compact_session(sid, model="mock-local", keep_tail=2))
        assert res["compacted"] is True
        assert len(res["saved_memories"]) == 1

        alice_mems = store.list_memories(owner="alice", allow_legacy=False)
        admin_mems = store.list_memories(owner="admin", allow_legacy=True)
        assert any("PostgreSQL 16" in m["content"] for m in alice_mems)
        assert not any("PostgreSQL 16" in m["content"] for m in admin_mems)
    finally:
        security.auth_limiter.reset()


def test_persisted_media_image_rehydrates_to_data_uri_for_vision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent_app, core, store, security, _ = _setup_agent(monkeypatch, tmp_path)
    try:
        media_dir = tmp_path / "workspace" / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        png_bytes = b"\x89PNG\r\n\x1a\nfakepngdata"
        (media_dir / "saved_sample.png").write_bytes(png_bytes)

        seen_user_contents: list = []

        async def _fake_run_turn(session_id, text, emit, model=None, **kwargs):
            seen_user_contents.append(kwargs.get("user_content"))
            await emit({"type": "done", "text": "seen", "wall_s": 0.01, "usage": {}, "tok_s": 1.0, "turn_id": "t1"})

        monkeypatch.setattr(core, "run_turn", _fake_run_turn)
        cli = TestClient(agent_app.app)
        hdr = {"X-Miyori-Request": "1"}
        auth = ("admin", "admin-pass-123")

        r = cli.post(
            "/api/chat",
            auth=auth,
            headers=hdr,
            json={"text": "describe", "images": ["api/media/file/saved_sample.png"]},
        )
        assert r.status_code == 200
        assert seen_user_contents
        img_part = seen_user_contents[0][1]
        expected_b64 = base64.b64encode(png_bytes).decode("ascii")
        assert img_part["image_url"]["url"] == f"data:image/png;base64,{expected_b64}"

        # Traversal in persisted media ref must be rejected with 404
        r_bad = cli.post(
            "/api/chat",
            auth=auth,
            headers=hdr,
            json={"text": "describe", "images": ["api/media/file/../secret.png"]},
        )
        assert r_bad.status_code == 404
    finally:
        security.auth_limiter.reset()


def test_chunk_split_tool_call_sse_and_malformed_json_recovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """/last30days pattern: fragmented 2-byte delta.tool_calls + malformed JSON tool error recovery."""
    _, core, store, security, tools = _setup_agent(monkeypatch, tmp_path)
    try:
        (tmp_path / "workspace" / "note.txt").write_text("alpha-beta-gamma", encoding="utf-8")
        full_args = json.dumps({"path": "note.txt"})

        # Build SSE response streams for 3 model steps inside one turn:
        # Step 1: valid read_file call whose arguments arrive in tiny 2-char delta chunks.
        # Step 2: malformed JSON arguments ("{bad") -> agent returns structured tool error to model instead of crashing.
        # Step 3: final assistant text answer.
        step_calls = {"n": 0}

        class _FakeStreamResp:
            status_code = 200

            def __init__(self, lines: list[str]) -> None:
                self._lines = lines

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def aiter_lines(self):
                for line in self._lines:
                    yield line

        class _FakeAsyncClient:
            def __init__(self, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def stream(self, method: str, url: str, **kwargs):
                step_calls["n"] += 1
                idx = step_calls["n"]
                if idx == 1:
                    lines = [
                        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"read_file","arguments":""}}]}}]}'
                    ]
                    for pos in range(0, len(full_args), 2):
                        frag = full_args[pos : pos + 2]
                        ev = {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": frag}}]}}]}
                        lines.append("data: " + json.dumps(ev))
                    lines.append('data: {"usage":{"prompt_tokens":10,"completion_tokens":5}}')
                    lines.append("data: [DONE]")
                    return _FakeStreamResp(lines)
                if idx == 2:
                    ev = {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_2", "function": {"name": "read_file", "arguments": "{bad"}}]}}]}
                    return _FakeStreamResp(["data: " + json.dumps(ev), "data: [DONE]"])
                return _FakeStreamResp([
                    'data: {"choices":[{"delta":{"content":"recovered-ok"}}],"usage":{"prompt_tokens":15,"completion_tokens":4}}',
                    "data: [DONE]",
                ])

        monkeypatch.setattr(core.httpx, "AsyncClient", _FakeAsyncClient)

        sid = store.new_session("mock-local", owner="admin")
        events: list[dict] = []

        async def _emit(ev: dict) -> None:
            events.append(ev)

        asyncio.run(core.run_turn(sid, "read note", _emit, model="mock-local", owner="admin", admin_user="admin"))

        assert any(ev.get("type") == "done" and ev.get("text") == "recovered-ok" for ev in events)
        tool_results = [ev for ev in events if ev.get("type") == "tool_result"]
        assert len(tool_results) == 2
        assert tool_results[0]["result"]["ok"] is True
        assert "alpha-beta-gamma" in tool_results[0]["result"]["content"]
        assert tool_results[1]["result"]["ok"] is False
        assert "bad tool JSON" in tool_results[1]["result"]["error"]

        turns = store.list_turns(session_id=sid, owner="admin", allow_legacy=True)
        assert turns and turns[0]["status"] == "completed"
    finally:
        security.auth_limiter.reset()


def test_member_media_isolation_models_fits_bypass_and_project_patch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent_app, core, store, security, _ = _setup_agent(monkeypatch, tmp_path)
    try:
        store.create_user("alice", "alice-pass-123", role="member")
        cli = TestClient(agent_app.app)
        hdr = {"X-Miyori-Request": "1"}
        alice = ("alice", "alice-pass-123")
        ws = tmp_path / "workspace"

        # 1. Admin shared media file cannot be upscaled or read by member
        (ws / "media").mkdir(parents=True, exist_ok=True)
        (ws / "media" / "admin_secret.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        monkeypatch.setattr(core, "_mcp_ready", True)
        monkeypatch.setitem(core.tools.REGISTRY, "mcp__comfy__upscale_image", lambda **kw: {"ok": True})
        r_cross = cli.post(
            "/api/media/generate",
            auth=alice,
            headers=hdr,
            json={"mode": "upscale", "source_image": "media/admin_secret.png", "model": "pulse2x", "scale": 2},
        )
        assert r_cross.status_code == 403

        # 2. Scoped member tool call inside api_media_generate + gen_video relocation to users/alice/media
        from agent import mcp as mcp_mod
        seen_scopes: list[str] = []

        def fake_gen_image(**kwargs):
            from agent import ctx_index as _ci
            seen_scopes.append(str(_ci.current_ctx_scope().get("owner") or ""))
            return {"ok": True, "content": "[image saved: media/alice_img.png]"}

        monkeypatch.setitem(core.tools.REGISTRY, "mcp__comfy__gen_image", fake_gen_image)
        r_img = cli.post("/api/media/generate", auth=alice, headers=hdr, json={"mode": "image", "prompt": "cat"})
        assert r_img.status_code == 200
        assert seen_scopes == ["alice"]

        (ws / "media" / "shared_vid.mp4").write_bytes(b"\x00\x00\x00\x18ftyp")
        monkeypatch.setattr(mcp_mod, "WORKSPACE", ws)
        tok = agent_app.ctx_index_mod.set_ctx_scope(owner="alice", allow_legacy=False)
        try:
            srv = mcp_mod.McpServer(name="comfy", url="http://127.0.0.1:9102/mcp")
            srv._tools = [{"name": "gen_video", "inputSchema": {"properties": {"prompt": {"type": "string"}}}}]
            monkeypatch.setattr(srv, "_allow_call", lambda: (True, False, 0.0, 1))
            monkeypatch.setattr(srv, "_record_transport_ok", lambda *a, **kw: None)
            monkeypatch.setattr(
                srv,
                "request",
                lambda method, params, timeout=None: {
                    "content": [{"type": "text", "text": json.dumps({"ok": True, "files": [{"workspace_path": "media/shared_vid.mp4"}]})}]
                },
            )
            res = srv.call("gen_video", {"prompt": "waves"})
        finally:
            agent_app.ctx_index_mod.reset_ctx_scope(tok)
        assert not (ws / "media" / "shared_vid.mp4").exists()
        assert (ws / "users" / "alice" / "media" / "shared_vid.mp4").is_file()
        assert "users/alice/media/shared_vid.mp4" in res["content"]

        # 3. media_file extension whitelist & nosniff header
        alice_dir = ws / "users" / "alice" / "media"
        (alice_dir / "bad.html").write_text("<script>alert(1)</script>", encoding="utf-8")
        assert cli.get("/api/media/file/bad.html", auth=alice).status_code == 404
        r_vid = cli.get("/api/media/file/shared_vid.mp4", auth=alice)
        assert r_vid.status_code == 200 and r_vid.headers.get("x-content-type-options") == "nosniff"

        # 4. DELETE /api/models/profile/fits cannot bypass admin RBAC (F-2)
        if agent_app.models_api is not None:
            r_del = cli.delete("/api/models/profile/fits", auth=alice, headers=hdr)
            assert r_del.status_code == 403

        # 5. PATCH /api/projects/{pid} resolves normalized member workspace path (F-7)
        rp = cli.post("/api/projects", auth=alice, headers=hdr, json={"name": "AliceApp", "kind": "local"}).json()
        pid = rp["project"]["id"]
        unnormalized = str(ws / "users" / "alice" / "projects" / "sub" / "tmp" / ".." / "proj")
        r_patch = cli.patch(
            f"/api/projects/{pid}",
            auth=alice,
            headers=hdr,
            json={"workspace_path": unnormalized},
        )
        assert r_patch.status_code == 200
        expected_root = str((ws / "users" / "alice" / "projects" / "sub" / "proj").resolve())
        assert r_patch.json()["project"]["workspace_path"] == expected_root
    finally:
        security.auth_limiter.reset()


def test_loopback_xff_rate_limit_isolation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIYORI_AUTH_MAX_FAILURES", "2")
    monkeypatch.setenv("MIYORI_AUTH_WINDOW_S", "60")
    agent_app, _, _, security, _ = _setup_agent(monkeypatch, tmp_path)
    try:
        cli = TestClient(agent_app.app)
        hdr1 = {"X-Miyori-Request": "1", "X-Forwarded-For": "203.0.113.10"}
        hdr2 = {"X-Miyori-Request": "1", "X-Forwarded-For": "203.0.113.11"}
        # Client 1 triggers limit for alice; testclient host defaults to "testclient", so test helper directly too
        from types import SimpleNamespace
        req_a = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"x-forwarded-for": "203.0.113.10"})
        req_b = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"x-forwarded-for": "203.0.113.11"})
        security.auth_limiter.record_failure(req_a, "alice")
        security.auth_limiter.record_failure(req_a, "alice")
        with pytest.raises(agent_app.HTTPException) as exc:
            security.auth_limiter.check(req_a, "alice")
        assert exc.value.status_code == 429
        security.auth_limiter.check(req_b, "alice")
    finally:
        security.auth_limiter.reset()
