"""Tests for multi-user session isolation, workspace build/preview/zip, providers, effort & thinking."""
from __future__ import annotations

import asyncio
import importlib
import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient


def _setup_app(monkeypatch, tmp_path):
    from models import registry as model_registry

    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    monkeypatch.setenv("MIYORI_MODELS_FILE", str(tmp_path / "missing-profiles.json"))
    monkeypatch.setattr(model_registry, "CATALOG", tmp_path / "missing-profiles.json")
    monkeypatch.setattr(model_registry, "STATE", tmp_path / "models" / "state.json")
    monkeypatch.setattr(model_registry, "LOCK", tmp_path / "models" / "state.lock")
    monkeypatch.setattr(model_registry, "LOG_DIR", tmp_path / "logs")

    from agent import app as agent_app, core, providers, store, tools
    importlib.reload(providers)
    importlib.reload(tools)
    importlib.reload(store)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return agent_app, core, providers, store, tools


def test_multi_user_isolation_and_cross_device_prefs(monkeypatch, tmp_path):
    agent_app, _, _, _, _ = _setup_app(monkeypatch, tmp_path)
    hdr = {"X-Miyori-Request": "1"}

    admin_cli = TestClient(agent_app.app)
    assert admin_cli.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "wrong"}).status_code == 401
    assert admin_cli.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"}).status_code == 200

    # Admin creates two employee accounts
    assert admin_cli.post("/api/users", headers=hdr, json={"username": "ivan", "password": "ivan-pass-1", "display_name": "Иван"}).status_code == 200
    assert admin_cli.post("/api/users", headers=hdr, json={"username": "anna", "password": "anna-pass-1", "display_name": "Анна"}).status_code == 200

    # Employees cannot create other users
    ivan_dev1 = TestClient(agent_app.app)
    assert ivan_dev1.post("/api/auth/login", headers=hdr, json={"username": "ivan", "password": "ivan-pass-1"}).status_code == 200
    assert ivan_dev1.post("/api/users", headers=hdr, json={"username": "x", "password": "xxxx"}).status_code == 403

    # Ivan creates a session, a project, a memory, and saves cross-device prefs
    ivan_sid = ivan_dev1.post("/api/sessions", headers=hdr).json()["id"]
    ivan_proj = ivan_dev1.post("/api/projects", headers=hdr, json={"name": "Ivan App"}).json()["project"]
    ivan_mem = ivan_dev1.post("/api/memories", headers=hdr, json={"content": "Ivan prefers TS"}).json()["memory"]
    assert ivan_dev1.put("/api/auth/prefs", headers=hdr, json={"prefs": {"themePreset": "tokyo-night", "lang": "ru"}}).status_code == 200

    # Ivan logs in from a brand-new second device -> sees exact same sessions, project, memory & prefs
    ivan_dev2 = TestClient(agent_app.app)
    r_login2 = ivan_dev2.post("/api/auth/login", headers=hdr, json={"username": "ivan", "password": "ivan-pass-1"})
    assert r_login2.status_code == 200
    assert r_login2.json()["user"]["prefs"]["themePreset"] == "tokyo-night"
    assert [s["id"] for s in ivan_dev2.get("/api/sessions").json()["sessions"]] == [ivan_sid]
    assert [p["id"] for p in ivan_dev2.get("/api/projects").json()["projects"]] == [ivan_proj["id"]]
    assert [m["id"] for m in ivan_dev2.get("/api/memories").json()["memories"]] == [ivan_mem["id"]]

    # Anna logs in -> strict isolation: sees zero of Ivan's resources and gets 404 on direct ID access
    anna_cli = TestClient(agent_app.app)
    assert anna_cli.post("/api/auth/login", headers=hdr, json={"username": "anna", "password": "anna-pass-1"}).status_code == 200
    assert anna_cli.get("/api/sessions").json()["sessions"] == []
    assert anna_cli.get("/api/projects").json()["projects"] == []
    assert anna_cli.get("/api/memories").json()["memories"] == []
    assert anna_cli.get(f"/api/sessions/{ivan_sid}/messages").status_code == 404
    assert anna_cli.delete(f"/api/sessions/{ivan_sid}", headers=hdr).status_code == 404
    assert anna_cli.get(f"/api/projects/{ivan_proj['id']}/files").status_code == 404
    assert anna_cli.patch(f"/api/memories/{ivan_mem['id']}", headers=hdr, json={"enabled": False}).status_code == 404

    # Logout invalidates session cookie
    assert ivan_dev1.post("/api/auth/logout", headers=hdr).status_code == 200
    assert ivan_dev1.get("/api/auth/me", headers=hdr).status_code == 401


def test_autonomous_project_files_preview_zip_and_remote_ssh_guards(monkeypatch, tmp_path):
    agent_app, core, _, store, tools = _setup_app(monkeypatch, tmp_path)
    hdr = {"X-Miyori-Request": "1"}
    cli = TestClient(agent_app.app)
    auth = ("admin", "admin-pass-123")

    # Browse local workspace dirs
    browse_dir = tmp_path / "workspace" / "projects" / "demo_parent"
    browse_dir.mkdir(parents=True, exist_ok=True)
    r_dirs = cli.get("/api/fs/dirs", auth=auth)
    assert r_dirs.status_code == 200
    assert any(d["name"] == "demo_parent" for d in r_dirs.json()["dirs"])

    # Reject SSH option injection
    r_bad_ssh = cli.post("/api/projects", auth=auth, headers=hdr, json={
        "name": "Evil SSH", "kind": "remote", "ssh_host": "-oProxyCommand=calc", "workspace_path": "/tmp/x",
    })
    assert r_bad_ssh.status_code == 400

    # Mock remote SSH mkdir cleanly
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class P:
            returncode = 0
            stdout = "/home/hp_local_llm/miyori-workspaces/site-remote\n"
            stderr = ""
        return P()

    monkeypatch.setattr(tools.subprocess, "run", fake_run)
    r_rem = cli.post("/api/projects", auth=auth, headers=hdr, json={
        "name": "Site Remote", "kind": "remote", "ssh_host": "hardpro-llm",
        "workspace_path": "/home/hp_local_llm/miyori-workspaces/site-remote", "create_dir": True,
    })
    assert r_rem.status_code == 200
    assert r_rem.json()["project"]["kind"] == "remote"
    assert calls and calls[0][0] == "ssh"

    # Local project auto-allocates server workspace, builds .html + .css, previews & zips cleanly
    rp = cli.post("/api/projects", auth=auth, headers=hdr, json={"name": "Landing Builder"})
    assert rp.status_code == 200
    proj = rp.json()["project"]
    pid = proj["id"]
    wroot = tmp_path / proj["workspace_path"]
    assert wroot.is_dir()

    # Scope tools inside project and create project files
    tok = tools.set_project_context(proj)
    try:
        assert tools.write_file("index.html", "<!doctype html><html><link rel='stylesheet' href='style.css'><h1>Miyori OK</h1></html>")["ok"]
        assert tools.write_file("style.css", "body { color: #b24c4a; }")["ok"]
    finally:
        tools.reset_project_context(tok)

    r_files = cli.get(f"/api/projects/{pid}/files", auth=auth)
    assert r_files.status_code == 200
    fdata = r_files.json()
    assert fdata["entry_html"] == "index.html"
    assert [f["path"] for f in fdata["files"]] == ["index.html", "style.css"]
    ptok = fdata["preview_token"]

    # Signed sandboxed preview serves HTML & CSS with CSP sandbox header; rejects forged token & path traversal
    r_prev = cli.get(f"/api/projects/{pid}/preview/{ptok}/index.html")
    assert r_prev.status_code == 200
    assert "Miyori OK" in r_prev.text
    assert "sandbox" in (r_prev.headers.get("content-security-policy") or "")
    assert cli.get(f"/api/projects/{pid}/preview/bad.tok/index.html").status_code == 403
    assert cli.get(f"/api/projects/{pid}/preview/{ptok}/..%2F..%2Fproviders.json").status_code == 404

    # Single file read + download + ZIP archive export
    r_read = cli.get(f"/api/projects/{pid}/file", auth=auth, params={"path": "style.css"})
    assert r_read.status_code == 200 and "#b24c4a" in r_read.json()["content"]
    r_zip = cli.get(f"/api/projects/{pid}/archive.zip", auth=auth)
    assert r_zip.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r_zip.content))
    assert sorted(zf.namelist()) == ["index.html", "style.css"]


def test_thinking_effort_demeanor_and_providers_orchestrator(monkeypatch, tmp_path):
    agent_app, core, providers, store, _ = _setup_app(monkeypatch, tmp_path)
    hdr = {"X-Miyori-Request": "1"}
    auth = ("admin", "admin-pass-123")
    cli = TestClient(agent_app.app)

    # Start tiny OpenAI-compatible HTTP server to test live discovery & orchestrator + worker delegation
    seen_bodies: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):
            if self.path in ("/v1/models", "/models"):
                payload = json.dumps({"object": "list", "data": [{"id": "orch-pro"}, {"id": "worker-local"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8"))
            seen_bodies.append(body)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            model = body.get("model")
            msgs = body.get("messages") or []
            last_role = msgs[-1].get("role") if msgs else ""
            if model == "orch-pro" and body.get("tools") and last_role != "tool":
                chunk1 = {"choices": [{"index": 0, "delta": {"reasoning_content": "Orchestrator planning...", "tool_calls": [{"index": 0, "id": "call_del_1", "type": "function", "function": {"name": "delegate_to_local_agent", "arguments": "{\"task\": \"check status\"}"}}]}}]}
                self.wfile.write(("data: " + json.dumps(chunk1) + "\n\ndata: [DONE]\n\n").encode())
            else:
                txt = "Worker result OK" if model == "worker-local" else "Orchestrator final answer"
                chunk = {"choices": [{"index": 0, "delta": {"content": txt}}], "usage": {"prompt_tokens": 100, "completion_tokens": 12}}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n").encode())

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        # Provider CRUD + secret masking + live /models discovery
        r_add = cli.post("/api/providers", auth=auth, headers=hdr, json={
            "id": "mock-openai", "kind": "custom", "label": "Mock Cloud",
            "base": f"http://127.0.0.1:{port}/v1", "api_key": "sk-secret-key-987654",
        })
        assert r_add.status_code == 200
        prov = r_add.json()["provider"]
        assert prov["masked_key"] == "sk-...7654"
        assert "sk-secret-key-987654" not in cli.get("/api/providers", auth=auth).text

        r_test = cli.post("/api/providers/mock-openai/test", auth=auth, headers=hdr)
        assert r_test.status_code == 200
        assert r_test.json()["ok"] is True
        assert "orch-pro" in r_test.json()["models"]

        assert cli.post("/api/providers/orchestrator", auth=auth, headers=hdr, json={
            "model": "api:mock-openai/orch-pro", "enabled": True,
        }).status_code == 200

        # Direct local call verifies thinking & effort max_tokens propagation
        monkeypatch.setattr(core, "MODEL_BASE", f"http://127.0.0.1:{port}")
        events: list[dict] = []

        async def emit(ev):
            events.append(ev)

        sid = store.new_session("worker-local", owner="admin")
        asyncio.run(core.run_turn(
            sid, "Run check", emit, model="worker-local",
            thinking=True, effort="high", tone="warm",
            traits={"warmth": "warm", "brevity": "short", "emoji": "none"},
            use_orchestrator=True, owner="admin", admin_user="admin",
        ))
        assert any(e.get("type") == "orchestrator" for e in events)
        assert any(e.get("type") == "tool" and e.get("name") == "delegate_to_local_agent" for e in events)
        assert any(e.get("type") == "done" and "Orchestrator final answer" in e.get("text", "") for e in events)
        # Verify demeanor & traits reached system prompt, and effort high reached max_tokens
        orch_req = seen_bodies[0]
        assert "warm, empathetic" in orch_req["messages"][0]["content"]
        assert "Do not use emojis." in orch_req["messages"][0]["content"]
        assert orch_req["max_tokens"] == 16384

        # Now disable orchestrator and verify direct worker request carries enable_thinking=True
        events.clear()
        seen_bodies.clear()
        cli.post("/api/providers/orchestrator", auth=auth, headers=hdr, json={"model": "", "enabled": False})
        asyncio.run(core.run_turn(
            sid, "Think direct", emit, model="worker-local",
            thinking=True, effort="low", tone="formal",
            use_orchestrator=False, owner="admin", admin_user="admin",
        ))
        assert seen_bodies[0]["chat_template_kwargs"]["enable_thinking"] is True
        assert seen_bodies[0]["max_tokens"] == 8192
        assert "executive business tone" in seen_bodies[0]["messages"][0]["content"]
    finally:
        srv.shutdown()


def test_local_provider_bypasses_system_http_proxy(monkeypatch, tmp_path):
    agent_app, _, _, _, _ = _setup_app(monkeypatch, tmp_path)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):
            if self.path in ("/v1/models", "/models"):
                payload = json.dumps({"object": "list", "data": [{"id": "local-model"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_response(404)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        cli = TestClient(agent_app.app)
        hdr = {"X-Miyori-Request": "1"}
        auth = ("admin", "admin-pass-123")
        r_add = cli.post("/api/providers", auth=auth, headers=hdr, json={
            "id": "local-proxy-bypass",
            "kind": "custom",
            "label": "Local Proxy Bypass",
            "base": f"http://127.0.0.1:{port}/v1",
            "api_key": "",
        })
        assert r_add.status_code == 200
        r_test = cli.post("/api/providers/local-proxy-bypass/test", auth=auth, headers=hdr)
        assert r_test.status_code == 200
        body = r_test.json()
        assert body["ok"] is True
        assert "local-model" in body["models"]
    finally:
        srv.shutdown()


def test_opencode_go_extra_request_headers():
    import agent.providers as providers

    assert providers.extra_request_headers(
        "https://opencode.ai/zen/go/v1/chat/completions", "sess_abc"
    ) == {"x-opencode-session": "sess_abc"}
    assert providers.extra_request_headers(
        "https://opencode.ai/zen/go/v1/chat/completions", ""
    ) == {"x-opencode-session": "miyori-session"}
    assert providers.extra_request_headers("https://api.openai.com/v1/chat/completions", "sess_abc") == {}
