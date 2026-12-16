"""U-2 tests: MCP gVisor/ToolHive sandbox isolation, stdio secret scrubbing, and Temporal worker unit."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
import yaml

from agent import app as agent_app
from agent import mcp as mcp_mod

HERE = Path(__file__).resolve().parent.parent


def test_stdio_env_scrubbing_blocks_host_secrets(monkeypatch) -> None:
    monkeypatch.setenv("MIYORI_PASS", "super-secret-admin-pass")
    monkeypatch.setenv("MIYORI_LANGFUSE_SECRET_KEY", "sk-lf-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    env = mcp_mod._safe_stdio_environ({"CUSTOM_MCP_FLAG": "1"})
    assert env.get("PATH") == "/usr/bin:/bin"
    assert env.get("CUSTOM_MCP_FLAG") == "1"
    assert "MIYORI_PASS" not in env
    assert "MIYORI_LANGFUSE_SECRET_KEY" not in env
    assert "OPENAI_API_KEY" not in env


def test_mcp_server_sandbox_command_builders_and_fail_closed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MIYORI_PASS", "do-not-leak")
    ws = tmp_path / "ws"
    ws.mkdir()

    # gVisor (runsc) sandbox command
    srv_gv = mcp_mod.McpServer(
        name="untrusted_gv",
        sandbox="gvisor",
        image="ghcr.io/example/mcp-tool:sha256-pinned",
        command="node",
        args=["server.js"],
        env={"ALLOWED_VAR": "ok"},
        cwd=str(ws),
    )
    cmd, env, workdir = srv_gv._build_stdio_command()
    assert cmd[:4] == ["docker", "run", "--rm", "-i"]
    assert "--runtime=runsc" in cmd
    assert "--read-only" in cmd
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges" in cmd
    assert "--network=none" in cmd
    assert "ALLOWED_VAR=ok" in cmd
    assert "MIYORI_PASS" not in env
    assert Path(workdir) == ws
    assert srv_gv.snapshot()["sandbox"] == "gvisor"

    # Missing image fails closed
    srv_no_img = mcp_mod.McpServer(name="bad_gv", sandbox="gvisor", command="node")
    with pytest.raises(mcp_mod.McpError, match="requires 'image'"):
        srv_no_img._build_stdio_command()

    # ToolHive fails closed (no silent unsandboxed fallback!) when thv is absent
    monkeypatch.setattr(mcp_mod.shutil, "which", lambda _name: None)
    srv_thv = mcp_mod.McpServer(name="untrusted_thv", sandbox="toolhive", image="fetch")
    with pytest.raises(mcp_mod.McpError, match="refusing unsandboxed fallback"):
        srv_thv._build_stdio_command()

    # ToolHive wraps cleanly when thv binary is present
    monkeypatch.setattr(mcp_mod.shutil, "which", lambda name: "/usr/local/bin/thv" if name == "thv" else None)
    thv_cmd, _, _ = srv_thv._build_stdio_command()
    assert thv_cmd[:2] == ["/usr/local/bin/thv", "run"]
    assert "--proxy-mode" in thv_cmd and "streamable-http" in thv_cmd
    assert "--read-only-rootfs" in thv_cmd
    assert "--transport" in thv_cmd and "stdio" in thv_cmd
    assert "--name" in thv_cmd
    assert "--proxy-port" in thv_cmd
    assert thv_cmd[-1] == "fetch"


def test_toolhive_start_and_stop_lifecycle(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(mcp_mod.shutil, "which", lambda name: "/usr/local/bin/thv" if name == "thv" else None)
    monkeypatch.setattr(mcp_mod, "_pick_free_loopback_port", lambda: 19922)

    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        return mcp_mod.subprocess.CompletedProcess(cmd, 0, "", "")

    class DummySock:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(mcp_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mcp_mod.socket, "create_connection", lambda *_a, **_kw: DummySock())

    srv = mcp_mod.McpServer(
        name="oci_tool",
        sandbox="toolhive",
        image="alpine/mcp:1.0",
        network="none",
        cwd=str(ws),
    )
    srv.start()
    assert srv._effective_url == "http://127.0.0.1:19922/mcp"
    assert srv.snapshot()["transport"] == "http"
    assert srv.snapshot()["endpoint"] == "alpine/mcp:1.0"
    assert calls[0][:2] == ["/usr/local/bin/thv", "run"]
    assert "--network" in calls[0] and "none" in calls[0]

    srv.stop()
    assert calls[-1][:2] == ["/usr/local/bin/thv", "rm"]
    assert calls[-1][2] == calls[0][calls[0].index("--name") + 1]
    assert srv._effective_url is None


def test_load_servers_sandbox_fields_and_api_route(tmp_path: Path, monkeypatch) -> None:
    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps({
            "servers": {
                "thirdparty": {
                    "sandbox": "gvisor",
                    "image": "alpine/mcp:1.0",
                    "args": ["--stdio"],
                    "network": "none",
                }
            }
        }),
        encoding="utf-8",
    )
    loaded = mcp_mod.load_servers(cfg)
    assert len(loaded) == 1
    assert loaded[0].sandbox == "gvisor"
    assert loaded[0].image == "alpine/mcp:1.0"
    assert loaded[0].network == "none"

    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "qa_u2"
    try:
        client = TestClient(agent_app.app)
        resp = client.get("/api/mcp/sandbox")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["stdio_env_scrubbing"] is True
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)


def test_compose_gvisor_runtime_knob_and_temporal_worker_systemd_unit() -> None:
    compose = yaml.safe_load((HERE / "config/mcp/docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    for bridge_svc in ("mcp-docs", "mcp-shell", "mcp-browser"):
        assert services[bridge_svc].get("runtime") == "${MCP_SANDBOX_RUNTIME:-runc}"
    # Host-networked loopback sidecars use runc by default or runsc-host (gVisor hostinet)
    assert services["mcp-comfy"].get("runtime") == "${MCP_HOST_SANDBOX_RUNTIME:-runc}"
    assert services["mcp-media"].get("runtime") == "${MCP_HOST_SANDBOX_RUNTIME:-runc}"
    assert services["mcp-onec"].get("runtime") == "${MCP_HOST_SANDBOX_RUNTIME:-runc}"

    unit_txt = (HERE / "examples/systemd/miyori-temporal-worker.service").read_text(encoding="utf-8")
    assert "bin/miyori-temporal-worker.py" in unit_txt
    assert "Restart=always" in unit_txt
