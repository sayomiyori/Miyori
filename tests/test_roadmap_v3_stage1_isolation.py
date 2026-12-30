"""Tests for Roadmap v3 Stage 1: isolation, symlink containment, device purge, secondary admin, rate limits."""

from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from agent import app as app_mod
from agent import core, ctx_index, devices, mcp, memory_graph, security, skills, store, tools


def _iso_db(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "stage1.sqlite"
    monkeypatch.setattr(store, "DB", db_path)
    store.close_thread_connections()
    store._INITIALIZED_DBS.clear()
    ctx_index._INITIALIZED_DBS.clear()
    devices._INITIALIZED_DBS.clear()
    memory_graph._INITIALIZED_DBS.clear()
    return db_path


def test_empty_owner_scope_never_coerces_to_wildcard(tmp_path, monkeypatch):
    _iso_db(tmp_path, monkeypatch)
    ctx_index.index_text("alpha private note", label="a.txt", session_id="s1", owner="alice")
    ctx_index.index_text("legacy public note", label="l.txt", session_id="s1", owner="")
    memory_graph.assert_fact("alice", "Alice", "uses", "secret_tool")
    memory_graph.assert_fact("", "Legacy", "uses", "public_tool")

    tok = ctx_index.set_ctx_scope(session_id="s1", owner="", allow_legacy=False)
    try:
        res_search = tools.ctx_search("private", limit=5)
        assert res_search.get("hits") == []
        res_stats = tools.ctx_stats_tool()
        assert res_stats.get("sources") == 1
        res_kg = tools.memory_graph_query(query="secret_tool")
        assert res_kg.get("facts") == []
    finally:
        ctx_index.reset_ctx_scope(tok)


def test_v1_chat_bearer_binds_to_bootstrap_admin_not_wildcard(tmp_path, monkeypatch):
    _iso_db(tmp_path, monkeypatch)
    sample_key = "k_" + ("9" * 16)
    monkeypatch.setattr(app_mod, "USER", "rootadmin")
    monkeypatch.setattr(app_mod, "PASS", sample_key)
    security.auth_limiter.reset()

    captured: dict[str, object] = {}

    async def fake_run_turn(sid, text, emit, *args, owner=None, admin_user=None, **kwargs):
        captured["owner"] = owner
        captured["admin_user"] = admin_user
        await emit({"type": "assistant", "text": "ok"})
        await emit({"type": "done", "wall_s": 0.01})

    monkeypatch.setattr(core, "run_turn", fake_run_turn)
    client = TestClient(app_mod.app)
    resp = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {sample_key}"},
        json={"model": "miyori-agent", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 200
    assert captured["owner"] == "rootadmin"
    assert captured["admin_user"] == "rootadmin"


def test_skills_load_skips_symlink_escaping_skills_dir(tmp_path, monkeypatch):
    outside = tmp_path / "outside.txt"
    outside.write_text("TOP_SECRET_MARKER", encoding="utf-8")
    skills_root = tmp_path / "skills"
    (skills_root / "safe").mkdir(parents=True)
    (skills_root / "safe" / "SKILL.md").write_text("---\nname: safe\n---\n\nSafe body\n", encoding="utf-8")
    (skills_root / "evil").mkdir(parents=True)
    link_path = skills_root / "evil" / "SKILL.md"
    monkeypatch.setattr(skills, "SKILLS_DIR", skills_root)
    try:
        link_path.symlink_to(outside)
        skills.load()
    except OSError:
        # Windows without SeCreateSymbolicLinkPrivilege: simulate an escaping Path.resolve()
        link_path.write_text("placeholder", encoding="utf-8")
        orig_resolve = Path.resolve

        def fake_resolve(self, strict=False):
            if self == link_path:
                return orig_resolve(outside, strict=strict)
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", fake_resolve)
        skills.load()

    names = [item["name"] for item in skills.list_detailed()]
    assert "safe" in names
    assert "evil" not in names
    assert "TOP_SECRET_MARKER" not in str(skills.list_detailed())


def test_delete_user_purges_device_pairings_and_awaits_turn_cancel(tmp_path, monkeypatch):
    _iso_db(tmp_path, monkeypatch)
    sample_pass = "p_" + ("7" * 10)
    monkeypatch.setattr(app_mod, "USER", "admin")
    monkeypatch.setattr(app_mod, "PASS", sample_pass)
    security.auth_limiter.reset()

    store.create_user("bob", sample_pass, role="member")
    pair = devices.create_pairing("bob", name_hint="laptop", ttl_s=3600)
    assert pair["code"]

    awaited = {"called": False}

    async def fake_wait(owner=None, allow_legacy=False, timeout=5.0):
        awaited["called"] = True
        assert owner == "bob"
        return 1

    monkeypatch.setattr(core, "cancel_owner_turns_and_wait", fake_wait)
    tok = store.issue_auth_token("admin")
    client = TestClient(app_mod.app)
    resp = client.delete(
        "/api/users/bob",
        cookies={app_mod.COOKIE_NAME: tok},
        headers={"X-Miyori-Request": "1"},
    )
    assert resp.status_code == 200
    assert awaited["called"] is True

    with pytest.raises(PermissionError, match="invalid pairing code"):
        devices.complete_pairing(pair["code"], name="laptop")


def test_secondary_admin_media_uses_shared_media_dir_and_member_gets_user_prefix(tmp_path, monkeypatch):
    _iso_db(tmp_path, monkeypatch)
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(mcp, "WORKSPACE", ws)
    monkeypatch.setattr(app_mod.core, "WORKSPACE", ws)
    monkeypatch.setattr(app_mod, "USER", "bootadmin")
    monkeypatch.setenv("MIYORI_USER", "bootadmin")

    sample_pass = "p_" + ("8" * 10)
    store.create_user("alice_admin", sample_pass, role="admin")
    store.create_user("bob_member", sample_pass, role="member")

    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
    srv = mcp.McpServer(name="comfy", url="http://127.0.0.1:9102/mcp")
    srv._initialized = True

    def fake_request(method, params=None, timeout=None):
        return {"content": [{"type": "image", "data": png_b64, "mimeType": "image/png"}]}

    monkeypatch.setattr(srv, "request", fake_request)

    tok_admin = ctx_index.set_ctx_scope(session_id="s1", owner="alice_admin", allow_legacy=False)
    try:
        out_admin = srv.call("gen_image", {"prompt": "cat"})
    finally:
        ctx_index.reset_ctx_scope(tok_admin)
    assert "[image saved: media/" in out_admin["content"]
    assert any((ws / "media").glob("mcp_comfy_*.png"))

    tok_member = ctx_index.set_ctx_scope(session_id="s2", owner="bob_member", allow_legacy=False)
    try:
        out_member = srv.call("gen_image", {"prompt": "dog"})
    finally:
        ctx_index.reset_ctx_scope(tok_member)
    assert "[image saved: users/bob_member/media/" in out_member["content"]
    assert any((ws / "users" / "bob_member" / "media").glob("mcp_comfy_*.png"))


def test_loopback_bucket_cap_and_device_pair_isolated_rate_keys(tmp_path, monkeypatch):
    _iso_db(tmp_path, monkeypatch)
    security.auth_limiter.reset()
    limiter = security.AuthRateLimiter()
    assert limiter._bucket_cap("ip:127.0.0.1", 8) == 64
    assert limiter._bucket_cap("ip:10.0.0.5", 8) == 16

    client = TestClient(app_mod.app)
    for _ in range(8):
        r = client.post("/api/devices/pair", json={"code": "BADCODE-1111"})
        assert r.status_code == 401
    # Bad code 1 is now rate limited, while a distinct code from another user on loopback is not blocked
    r_locked = client.post("/api/devices/pair", json={"code": "BADCODE-1111"})
    assert r_locked.status_code == 429
    r_other = client.post("/api/devices/pair", json={"code": "OTHERCODE-2222"})
    assert r_other.status_code == 401
