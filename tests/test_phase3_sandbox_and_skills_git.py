"""Tests for Phase 3 hardened MCP sandboxing and git/subtree skills versioning."""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest
import yaml

from agent import mcp as mcp_mod, skills as skills_mod

HERE = Path(__file__).resolve().parents[1]
COMPOSE_PATH = HERE / "config/mcp/docker-compose.yml"


def test_mcp_compose_container_hardening_invariants() -> None:
    data = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    services = data["services"]
    for name in ("mcp-docs", "mcp-comfy", "mcp-onec", "mcp-media", "mcp-shell", "mcp-browser"):
        svc = services[name]
        assert svc.get("read_only") is True, f"{name} must enable read_only rootfs"
        assert "ALL" in (svc.get("cap_drop") or []), f"{name} must drop ALL capabilities"
        assert "no-new-privileges:true" in (svc.get("security_opt") or []), (
            f"{name} must set no-new-privileges:true"
        )
        tmpfs = [str(x) for x in (svc.get("tmpfs") or [])]
        assert any(t.startswith("/tmp:") and "nosuid" in t for t in tmpfs), (
            f"{name} must mount bounded /tmp tmpfs with nosuid: {tmpfs}"
        )
        if name != "mcp-shell":
            assert any(t.startswith("/tmp:") and "noexec" in t for t in tmpfs), (
                f"{name} must mount /tmp with noexec: {tmpfs}"
            )
    assert "@sha256:" in str(services["mcp-browser"]["image"])


def test_mcp_sidecars_block_workspace_escape_and_symlinks(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")

    monkeypatch.setenv("WORKSPACE", str(ws))
    monkeypatch.setenv("DOCS_ROOTS", "")
    monkeypatch.setenv("MCP_HOST", "127.0.0.1")

    mcp_pkg_dir = str(HERE / "config/mcp")
    if mcp_pkg_dir not in sys.path:
        sys.path.insert(0, mcp_pkg_dir)

    import types

    class _FakeFastMCP:
        def __init__(self, name: str, **kwargs) -> None:
            self.name = name
            self.kwargs = kwargs

        def tool(self):
            return lambda fn: fn

        def run(self, **kwargs) -> None:
            return None

    fake_mcp = types.ModuleType("mcp")
    fake_srv = types.ModuleType("mcp.server")
    fake_fmcp = types.ModuleType("mcp.server.fastmcp")
    fake_fmcp.FastMCP = _FakeFastMCP  # type: ignore[attr-defined]
    fake_fmcp.Image = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", fake_mcp)
    monkeypatch.setitem(sys.modules, "mcp.server", fake_srv)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fake_fmcp)

    from miyori_mcp import common, docs_srv, media_srv, shell_srv

    importlib.reload(common)
    importlib.reload(docs_srv)
    importlib.reload(media_srv)
    importlib.reload(shell_srv)

    for probe in ("../../etc/passwd", "../secret.txt", str(outside)):
        with pytest.raises(PermissionError):
            common.resolve_path(probe)

    link = ws / "escape-link.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pass
    else:
        with pytest.raises(PermissionError):
            common.resolve_path("escape-link.txt")

    res_doc = json.loads(docs_srv.doc_read("../secret.txt"))
    assert res_doc["ok"] is False
    assert "outside allowed roots" in res_doc["error"]

    res_media = json.loads(media_srv.analyze_image("../secret.txt"))
    assert res_media["ok"] is False
    assert "outside allowed roots" in res_media["error"]


def test_mcp_consequential_calls_recorded_with_secret_redaction(monkeypatch) -> None:
    mcp_mod.clear_call_logs()
    srv = mcp_mod.McpServer(name="shell", url="http://127.0.0.1:9105/mcp")

    def fake_req(method: str, params=None, timeout=None):
        assert method == "tools/call"
        return {"content": [{"type": "text", "text": "ok"}], "isError": False}

    monkeypatch.setattr(srv, "request", fake_req)
    out = srv.call("run", {"command": "ls", "api_key": "sk-secret-123", "token": "tok-abc"})
    assert out["ok"] is True

    logs = mcp_mod.recent_call_logs(limit=10)
    assert len(logs) == 1
    assert logs[0]["server"] == "shell"
    assert logs[0]["tool"] == "run"
    assert logs[0]["status"] == "ok"
    assert logs[0]["args"]["api_key"] == "***"
    assert logs[0]["args"]["token"] == "***"


def test_skills_git_history_rollback_and_subtree(tmp_path: Path, monkeypatch) -> None:
    skills_dir = tmp_path / "skills"
    monkeypatch.setenv("MIYORI_SKILLS_GIT", "1")
    monkeypatch.setattr(skills_mod, "SKILLS_DIR", skills_dir)

    v1 = skills_mod.save_skill("deploy-check", "Check v1", "# Deploy v1\nStep 1")
    assert "commit" in v1 and len(str(v1["commit"])) >= 7

    v2 = skills_mod.save_skill("deploy-check", "Check v2", "# Deploy v2\nStep 2")
    assert v2["commit"] != v1["commit"]

    hist = skills_mod.skill_history("deploy-check", limit=10)
    assert len(hist) >= 2
    assert hist[0]["sha"] == v2["commit"]
    assert hist[1]["sha"] == v1["commit"]

    rb = skills_mod.rollback_skill("deploy-check", str(v1["commit"]))
    assert "Step 1" in str(rb["body"])
    assert "Step 2" not in str(rb["body"])
    assert "Step 1" in skills_mod.read("deploy-check")

    # Subtree import from a local temporary git repository
    pack_repo = tmp_path / "pack-repo"
    pack_repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=pack_repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Pack Author"], cwd=pack_repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "pack@example.com"], cwd=pack_repo, check=True, capture_output=True)
    (pack_repo / "SKILL.md").write_text(
        "---\nname: vendor-pack\ndescription: \"Vendor skill pack\"\n---\n\n# Vendor Pack\nUse carefully.\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "SKILL.md"], cwd=pack_repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init pack"], cwd=pack_repo, check=True, capture_output=True)

    sub_res = skills_mod.import_subtree("vendor-pack", str(pack_repo), ref="main")
    assert sub_res["ok"] is True
    assert any(item["name"] == "vendor-pack" for item in skills_mod.index())
    assert "Use carefully." in skills_mod.read("vendor-pack")


def test_skills_rollback_api_rbac(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SKILLS_DIR", str(tmp_path / "workspace" / "skills"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    monkeypatch.setenv("MIYORI_SKILLS_GIT", "1")

    from agent import app as agent_app, core, store

    importlib.reload(store)
    importlib.reload(skills_mod)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []

    hdr = {"X-Miyori-Request": "1"}
    with TestClient(agent_app.app) as admin:
        assert admin.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"}).status_code == 200
        assert admin.post("/api/users", headers=hdr, json={"username": "alice", "password": "alice-pass1"}).status_code == 200

        r1 = admin.post("/api/skills", headers=hdr, json={"name": "audit-skill", "description": "d1", "body": "body v1"})
        assert r1.status_code == 200
        sha1 = r1.json()["skill"]["commit"]
        r2 = admin.post("/api/skills", headers=hdr, json={"name": "audit-skill", "description": "d2", "body": "body v2"})
        assert r2.status_code == 200

        r_hist = admin.get("/api/skills/history?name=audit-skill")
        assert r_hist.status_code == 200
        assert len(r_hist.json()["history"]) >= 2

        alice = TestClient(agent_app.app)
        assert alice.post("/api/auth/login", headers=hdr, json={"username": "alice", "password": "alice-pass1"}).status_code == 200
        assert alice.post("/api/skills/audit-skill/rollback", headers=hdr, json={"rev": sha1}).status_code == 403

        r_rb = admin.post("/api/skills/audit-skill/rollback", headers=hdr, json={"rev": sha1})
        assert r_rb.status_code == 200
        assert r_rb.json()["skill"]["body"] == "body v1"
