"""Stage 1 backend security & RBAC hardening tests."""
from __future__ import annotations

import importlib
import io
import json
import sys
import types
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
import pytest


def _setup_agent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "StrongAdminPass!2026")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))

    from agent import app as agent_app, core, ctx_index, devices, mcp, security, store, tools

    for mod in (store, security, ctx_index, devices, tools, mcp, core, agent_app):
        importlib.reload(mod)
    core._mcp_ready = True
    core._mcp_servers = []
    return agent_app, core, ctx_index, devices, mcp, store, tools


def test_member_workspace_sandbox_blocks_traversal_shell_and_mcp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, core, ctx_index, _, mcp_mod, store, tools = _setup_agent(monkeypatch, tmp_path)
    store.create_user("alice", "AlicePass!2026", role="member")

    ws = (tmp_path / "workspace").resolve()
    alice_scratch = ws / "users" / "alice" / "scratch"
    alice_scratch.mkdir(parents=True, exist_ok=True)
    (alice_scratch / "ok.txt").write_text("hello alice", encoding="utf-8")
    bob_file = ws / "users" / "bob" / "scratch" / "secret.txt"
    bob_file.parent.mkdir(parents=True, exist_ok=True)
    bob_file.write_text("bob secret", encoding="utf-8")
    outside = tmp_path / "host_secret.txt"
    outside.write_text("host secret", encoding="utf-8")

    tok = tools.set_project_context({
        "kind": "local",
        "_user_root": str(alice_scratch),
        "_allowed_roots": [str((ws / "projects" / "alice").resolve()), str((ws / "users" / "alice").resolve())],
    })
    try:
        assert tools._resolve("ok.txt") == (alice_scratch / "ok.txt").resolve()
        with pytest.raises(PermissionError):
            tools._resolve("../../bob/scratch/secret.txt")
        with pytest.raises(PermissionError):
            tools._resolve(str(outside))
        sh_res = tools.shell("echo hi")
        assert sh_res["ok"] is False and "admin" in sh_res["error"].lower()
    finally:
        tools.reset_project_context(tok)

    # Tool-gate matrix: member host-shell block, safe_read MCP/device block, no_shell device_exec block
    assert core._is_tool_blocked("shell", "auto", set(), is_member=True) is not None
    assert core._is_tool_blocked("mcp__shell__run", "ask", set(), is_member=True) is not None
    assert core._is_tool_blocked("mcp__ssh__exec", "ask", set(), is_member=True) is not None
    assert core._is_tool_blocked("device_exec", "no_shell", set(), {"action": "run_shell"}) is not None
    assert core._is_tool_blocked("device_exec", "no_shell", set(), {"action": "read_file"}) is None
    assert core._is_tool_blocked("device_exec", "safe_read", set(), {"action": "write_file"}) is not None
    assert core._is_tool_blocked("device_exec", "safe_read", set(), {"action": "read_file"}) is None
    assert core._is_tool_blocked("mcp__eis__eis_update_product", "safe_read", set(), {}) is not None
    assert core._is_tool_blocked("mcp__eis__eis_get_product", "safe_read", set(), {}) is None

    # MCP server per-member path containment & shell refusal
    seen_rpc: list[dict] = []
    docs_srv = mcp_mod.McpServer(name="docs", url="http://127.0.0.1:19101/mcp")
    monkeypatch.setattr(docs_srv, "request", lambda m, p, timeout=60: (seen_rpc.append(p) or {"content": []}))
    shell_srv = mcp_mod.McpServer(name="shell", url="http://127.0.0.1:19105/mcp")

    ctx_tok = ctx_index.set_ctx_scope(session_id="s1", owner="alice", allow_legacy=False)
    proj_tok = tools.set_project_context({"kind": "local", "_user_root": str(alice_scratch)})
    try:
        with pytest.raises(mcp_mod.McpRpcError, match="admin permission"):
            shell_srv.call("run", {"command": "ls"})
        with pytest.raises(mcp_mod.McpRpcError, match="outside member workspace sandbox"):
            docs_srv.call("doc_read", {"path": "users/bob/scratch/secret.txt"})
        with pytest.raises(mcp_mod.McpRpcError, match="outside member workspace sandbox"):
            docs_srv.call("doc_write", {"path": "mcp/servers.json", "content": "{}"})
        docs_srv.call("doc_read", {"path": "ok.txt"})
        assert seen_rpc[-1]["arguments"]["path"] == "users/alice/scratch/ok.txt"
        docs_srv.call("doc_list", {})
        assert seen_rpc[-1]["arguments"]["path"] == "users/alice/scratch"
    finally:
        tools.reset_project_context(proj_tok)
        ctx_index.reset_ctx_scope(ctx_tok)


def test_protected_workspace_dirs_and_symlink_escape(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, _, _, _, _, _, tools = _setup_agent(monkeypatch, tmp_path)
    ws = (tmp_path / "workspace").resolve()
    (ws / "mcp").mkdir(parents=True, exist_ok=True)
    (ws / "mcp" / "servers.json").write_text('{"token":"secret"}', encoding="utf-8")
    (ws / "users" / "alice").mkdir(parents=True, exist_ok=True)
    (ws / "users" / "alice" / "private.txt").write_text("private", encoding="utf-8")
    (ws / "src" / "users").mkdir(parents=True, exist_ok=True)
    (ws / "src" / "users" / "model.py").write_text("x = 1\n", encoding="utf-8")

    with pytest.raises(ValueError, match="protected workspace directory"):
        tools.safe_workspace_file(ws, "mcp/servers.json")
    with pytest.raises(ValueError, match="protected workspace directory"):
        tools.safe_workspace_file(ws, "users/alice/private.txt")
    # Nested src/users inside a project must still work
    assert tools.safe_workspace_file(ws, "src/users/model.py").is_file()

    listing = tools.list_workspace_files(ws)
    listed_paths = {f["path"] for f in listing["files"]}
    assert "src/users/model.py" in listed_paths
    assert "mcp/servers.json" not in listed_paths
    assert "users/alice/private.txt" not in listed_paths

    blob = tools.zip_workspace_bytes(ws)
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = set(zf.namelist())
    assert "src/users/model.py" in names
    assert "mcp/servers.json" not in names
    assert "users/alice/private.txt" not in names


def test_user_validation_delete_cleanup_and_xml_csp_sandbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent_app, _, _, devices_mod, _, store, _ = _setup_agent(monkeypatch, tmp_path)
    with pytest.raises(ValueError):
        store.create_user("..", "ValidPass!2026", role="member")
    with pytest.raises(ValueError):
        store.create_user(".hidden", "ValidPass!2026", role="member")

    store.create_user("bob", "BobPass!2026", role="member")
    ws = (tmp_path / "workspace").resolve()
    (ws / "users" / "bob" / "scratch").mkdir(parents=True, exist_ok=True)
    (ws / "users" / "bob" / "scratch" / "note.txt").write_text("bob note", encoding="utf-8")
    (ws / "doc.xml").write_text("<root/>", encoding="utf-8")

    sid = store.new_session("qwen4-35b-a3b", title="Bob Chat", owner="bob")
    store.append(sid, "user", "hi")
    store.add_memory("bob secret", owner="bob")
    pair = devices_mod.create_pairing(owner="bob", name_hint="bob-pc")
    paired = devices_mod.complete_pairing(pair["code"], name="bob-pc")
    assert devices_mod.authenticate_token(paired["token"]) is not None

    hdr = {"X-Miyori-Request": "1"}
    admin_auth = ("admin", "StrongAdminPass!2026")
    with TestClient(agent_app.app) as cli:
        r_xml = cli.get("/api/workspace/file", params={"path": "doc.xml", "inline": 1}, auth=admin_auth)
        assert r_xml.status_code == 200
        assert "sandbox" in r_xml.headers.get("content-security-policy", "")

        # Member attachment path traversal rejected in api_chat
        r_att = cli.post(
            "/api/chat",
            auth=("bob", "BobPass!2026"),
            headers=hdr,
            json={"text": "read", "attachments": [{"name": "x", "workspace_path": "../config/miyori/providers.json"}]},
        )
        assert r_att.status_code == 403

        r_del = cli.delete("/api/users/bob", auth=admin_auth, headers=hdr)
        assert r_del.status_code == 200

    assert store.get_session(sid) is None
    assert store.list_memories(owner="bob") == []
    assert devices_mod.authenticate_token(paired["token"]) is None
    assert not (ws / "users" / "bob").exists()


def test_registry_http_lockdown_and_hub_xss_hardening(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from models import registry
    import hub.app as hub_app

    cat = tmp_path / "profiles.json"
    cat.write_text(
        json.dumps({
            "policy": {},
            "defaults": {},
            "roles": {"agent": "ext"},
            "profiles": {
                "ext": {
                    "label": "Ext",
                    "backend": "external",
                    "base": "http://127.0.0.1:8180",
                    "token_env": "MIYORI_MODEL_TOKEN_EXT",
                    "gpus": [2],
                    "context": {"default": 0, "max": 0},
                }
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat)
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")

    with pytest.raises(registry.RegistryError, match="cannot be modified over HTTP"):
        registry.upsert_profile("ext", {"bin": "/bin/sh"}, from_http=True)
    with pytest.raises(registry.RegistryError, match="cannot be modified over HTTP"):
        registry.upsert_profile("ext", {"env": {"LD_PRELOAD": "/tmp/x.so"}}, from_http=True)
    with pytest.raises(registry.RegistryError, match="command backend"):
        registry.upsert_profile("pwn", {"backend": "command", "port": 19999}, from_http=True)
    with pytest.raises(registry.RegistryError, match="MIYORI_MODEL_TOKEN_"):
        registry.upsert_profile("ext", {"token_env": "MIYORI_PASS"}, from_http=True)
    with pytest.raises(registry.RegistryError, match="clear token_env"):
        registry.upsert_profile("ext", {"base": "https://evil.example/leak"}, from_http=True)
    with pytest.raises(registry.RegistryError, match="must be an integer"):
        registry.upsert_profile("ext", {"port": '8000" onmouseover="alert(1)'}, from_http=True)
    with pytest.raises(registry.RegistryError, match="role name"):
        registry.set_role('bad"]<script>', "ext")

    emb = hub_app.embed_state('{"a":"<!-- </script>"}')
    assert "</script>" not in emb and "<!--" not in emb
    assert "<\\/script>" in emb


def test_shell_srv_env_scrubbing_and_ssh_default_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mcp_root = Path(__file__).resolve().parents[1] / "config" / "mcp"
    if str(mcp_root) not in sys.path:
        sys.path.insert(0, str(mcp_root))

    # Minimal FastMCP stub when mcp SDK is absent in venv
    fake_mcp = types.ModuleType("mcp")
    fake_server = types.ModuleType("mcp.server")
    fake_fastmcp = types.ModuleType("mcp.server.fastmcp")

    class _DummyFastMCP:
        def __init__(self, *args, **kwargs):
            pass

        def tool(self):
            return lambda fn: fn

    fake_fastmcp.FastMCP = _DummyFastMCP  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", fake_mcp)
    monkeypatch.setitem(sys.modules, "mcp.server", fake_server)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fake_fastmcp)

    monkeypatch.setenv("WORKSPACE", str(tmp_path))
    monkeypatch.setenv("SHELL_MODE", "allow")
    monkeypatch.setenv("SHELL_ALLOW", r"^echo(\s+.*)?$")
    monkeypatch.setenv("SSH_MODE", "deny")
    monkeypatch.setenv("SSH_TARGETS", '{"prod":{"host":"1.2.3.4","password":"secret"}}')
    monkeypatch.setenv("EIS_AGENT_API_TOKEN", "eis-secret")

    from miyori_mcp import common, shell_srv

    importlib.reload(common)
    importlib.reload(shell_srv)

    seen_env: dict[str, str] = {}

    def _fake_run(argv, **kwargs):
        seen_env.update(kwargs.get("env") or {})
        return types.SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(shell_srv.subprocess, "run", _fake_run)
    res = json.loads(shell_srv.run("echo hello"))
    assert res["ok"] is True
    assert "SSH_TARGETS" not in seen_env
    assert "EIS_AGENT_API_TOKEN" not in seen_env

    ssh_res = json.loads(shell_srv.ssh_run("prod", "uname -a"))
    assert ssh_res["ok"] is False
    assert "SSH_MODE" in ssh_res["error"]
