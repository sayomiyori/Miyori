"""Tests for Slice 4 (T-5.1): outbound HTTP long-polling Device Agent + path sandbox."""
from __future__ import annotations

import importlib.util
import importlib
from pathlib import Path
import sqlite3
import threading
import time

from fastapi.testclient import TestClient


def _load_device_cli():
    spec = importlib.util.spec_from_file_location("miyori_device_cli", Path("bin/miyori-device.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))

    from agent import app as agent_app, core, ctx_index, devices, store, tools

    importlib.reload(store)
    importlib.reload(devices)
    importlib.reload(ctx_index)
    importlib.reload(tools)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return agent_app, core, ctx_index, devices, store, tools


def test_device_pairing_sha256_auth_isolation_and_long_poll(monkeypatch, tmp_path):
    agent_app, core, ctx_index, devices, store, tools = _setup(monkeypatch, tmp_path)
    hdr = {"X-Miyori-Request": "1"}

    admin = TestClient(agent_app.app)
    assert admin.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"}).status_code == 200
    assert admin.post("/api/users", headers=hdr, json={"username": "bob", "password": "bob-pass-12"}).status_code == 200
    assert admin.post("/api/users", headers=hdr, json={"username": "alice", "password": "alice-pass1"}).status_code == 200

    bob = TestClient(agent_app.app)
    alice = TestClient(agent_app.app)
    assert bob.post("/api/auth/login", headers=hdr, json={"username": "bob", "password": "bob-pass-12"}).status_code == 200
    assert alice.post("/api/auth/login", headers=hdr, json={"username": "alice", "password": "alice-pass1"}).status_code == 200

    # Start pairing for bob
    r_start = bob.post("/api/devices/pair/start", headers=hdr, json={"name_hint": "bob-laptop", "ttl_s": 300})
    assert r_start.status_code == 200
    code = r_start.json()["code"]

    # Complete pairing (no cookies, single-use code -> returns raw token once)
    anon = TestClient(agent_app.app)
    r_pair = anon.post(
        "/api/devices/pair",
        json={
            "code": code,
            "name": "Bob Laptop",
            "platform": "Windows",
            "root_path": "E:/BobWork",
            "capabilities": ["list_dir", "read_file", "write_file"],
        },
    )
    assert r_pair.status_code == 200
    paired = r_pair.json()
    dev_id = paired["id"]
    raw_token = paired["token"]
    assert raw_token.startswith("mdev_")

    # Reusing single-use pairing code fails
    assert anon.post("/api/devices/pair", json={"code": code}).status_code == 401

    # Expired code fails
    r_exp = bob.post("/api/devices/pair/start", headers=hdr, json={"name_hint": "exp"})
    exp_code = r_exp.json()["code"]
    con = sqlite3.connect(store.DB)
    con.execute("UPDATE device_pairings SET expires=? WHERE code=?", (time.time() - 5, exp_code))
    con.commit()
    con.close()
    assert anon.post("/api/devices/pair", json={"code": exp_code}).status_code == 401

    # Token is stored hashed (never raw)
    con = sqlite3.connect(store.DB)
    stored_hash = con.execute("SELECT token_hash FROM devices WHERE id=?", (dev_id,)).fetchone()[0]
    con.close()
    assert stored_hash != raw_token
    assert len(stored_hash) == 64

    # Alice cannot see, execute against, or revoke Bob's device
    assert alice.get("/api/devices").json()["devices"] == []
    assert alice.delete(f"/api/devices/{dev_id}", headers=hdr).status_code == 404
    assert [d["id"] for d in bob.get("/api/devices").json()["devices"]] == [dev_id]

    tok_a = ctx_index.set_ctx_scope(owner="alice", allow_legacy=False)
    try:
        res_cross = tools.call("device_exec", {"device_id": dev_id, "action": "read_file", "path": "a.txt"})
        assert res_cross["ok"] is False
    finally:
        ctx_index.reset_ctx_scope(tok_a)

    # Risk classification depends on action
    assert core.classify_tool_risk("device_exec", {"action": "read_file"}) == "read"
    assert core.classify_tool_risk("device_exec", {"action": "write_file"}) == "write"
    assert core.classify_tool_risk("device_exec", {"action": "run_shell"}) == "dangerous"

    # End-to-end HTTP long-poll dispatch + reply roundtrip
    result_box: list[dict] = []

    def _run_dispatch():
        tok_b = ctx_index.set_ctx_scope(owner="bob", allow_legacy=False)
        try:
            result_box.append(
                tools.call(
                    "device_exec",
                    {"device_id": dev_id, "action": "read_file", "path": "hello.txt", "timeout": 10},
                )
            )
        finally:
            ctx_index.reset_ctx_scope(tok_b)

    t = threading.Thread(target=_run_dispatch, daemon=True)
    t.start()

    dev_hdr = {"Authorization": f"Bearer {raw_token}"}
    poll_r = anon.get("/api/devices/poll?timeout=5", headers=dev_hdr)
    assert poll_r.status_code == 200
    cmd = poll_r.json()["command"]
    assert cmd["action"] == "read_file"
    assert cmd["params"]["path"] == "hello.txt"

    rep_r = anon.post(
        f"/api/devices/reply/{cmd['req_id']}",
        headers=dev_hdr,
        json={"ok": True, "result": {"content": "from laptop"}},
    )
    assert rep_r.status_code == 200
    t.join(timeout=5)
    assert result_box and result_box[0]["ok"] is True
    assert result_box[0]["result"]["content"] == "from laptop"

    # Revoking device blocks further polling
    assert bob.delete(f"/api/devices/{dev_id}", headers=hdr).status_code == 200
    assert anon.get("/api/devices/poll?timeout=0.1", headers=dev_hdr).status_code == 401


def test_device_cli_sandbox_traversal_and_capabilities(tmp_path):
    cli_mod = _load_device_cli()
    root = tmp_path / "sandbox"
    outside = tmp_path / "secret.txt"
    root.mkdir()
    outside.write_text("top-secret", encoding="utf-8")
    (root / "ok.txt").write_text("hello", encoding="utf-8")

    # Traversal and absolute paths blocked
    for bad in ("../secret.txt", "../../secret.txt", str(outside)):
        r = cli_mod.execute_command(root, {"action": "read_file", "params": {"path": bad}})
        assert r["ok"] is False

    # Symlink escape rejected when symlinks are supported
    link = root / "escape_link.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pass
    else:
        r_sym = cli_mod.execute_command(root, {"action": "read_file", "params": {"path": "escape_link.txt"}})
        assert r_sym["ok"] is False

    # Capability gates (--allow-write / --allow-shell off by default)
    r_list = cli_mod.execute_command(root, {"action": "list_dir", "params": {"path": "."}})
    assert r_list["ok"] is True
    assert any(e["name"] == "ok.txt" for e in r_list["result"]["entries"])

    r_no_write = cli_mod.execute_command(root, {"action": "write_file", "params": {"path": "x.txt", "content": "1"}})
    assert r_no_write["ok"] is False
    r_write = cli_mod.execute_command(
        root, {"action": "write_file", "params": {"path": "sub/x.txt", "content": "abc"}}, allow_write=True
    )
    assert r_write["ok"] is True
    assert (root / "sub" / "x.txt").read_text(encoding="utf-8") == "abc"

    r_no_shell = cli_mod.execute_command(root, {"action": "run_shell", "params": {"command": "echo hi"}})
    assert r_no_shell["ok"] is False
