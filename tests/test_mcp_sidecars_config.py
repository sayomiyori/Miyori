"""Static invariant checks for the MCP sidecar compose topology and host binding."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parents[1]
COMPOSE_PATH = HERE / "config/mcp/docker-compose.yml"
SERVERS_PATH = HERE / "config/mcp/servers.json"
PROFILES_PATH = HERE / "config/miyori/profiles.json"
SIDECARS = (
    HERE / "config/mcp/miyori_mcp/comfy_srv.py",
    HERE / "config/mcp/miyori_mcp/media_srv.py",
    HERE / "config/mcp/miyori_mcp/docs_srv.py",
    HERE / "config/mcp/miyori_mcp/shell_srv.py",
    HERE / "config/mcp/miyori_mcp/onec_srv.py",
    HERE / "config/mcp/miyori_mcp/eis_srv.py",
)
DEFAULT_PROFILES_PATH = HERE / "models/profiles.json"


def _env_lookup(env_block: object) -> dict[str, str]:
    if isinstance(env_block, dict):
        return {str(k): str(v) for k, v in env_block.items()}
    if isinstance(env_block, list):
        out: dict[str, str] = {}
        for item in env_block:
            if isinstance(item, str) and "=" in item:
                k, v = item.split("=", 1)
                out[k] = v
        return out
    return {}


def test_mcp_compose_loopback_and_host_network_invariants() -> None:
    data = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    services = data["services"]

    for name in ("mcp-comfy", "mcp-media", "mcp-onec", "mcp-eis"):
        svc = services[name]
        assert svc.get("network_mode") == "host", f"{name} must use host networking"
        assert "ports" not in svc, f"{name} with host network must not declare ports"
        env_map = _env_lookup(svc.get("environment"))
        assert env_map.get("MCP_HOST") == "127.0.0.1", f"{name} must bind loopback via MCP_HOST"

    comfy = services["mcp-comfy"]
    comfy_env = _env_lookup(comfy.get("environment"))
    assert comfy_env.get("COMFY_OUTPUT_DIR") == "/out"
    assert comfy_env.get("COMFY_WORKFLOW_DIR") == "/app/workflows"
    volumes = comfy.get("volumes") or []
    assert any(
        isinstance(v, str) and v.endswith(":/app/workflows:ro") for v in volumes
    ), f"mcp-comfy must mount workflows read-only at /app/workflows: {volumes}"
    assert any(
        isinstance(v, str) and v.endswith(":/workspace") for v in volumes
    ), f"mcp-comfy must mount workspace at /workspace: {volumes}"

    for name, svc in services.items():
        if name != "mcp-browser":
            user_val = str(svc.get("user") or "")
            assert user_val == "${MCP_UID:-1000}:${MCP_GID:-1000}", (
                f"{name} must map operator UID/GID for writable mounts: {user_val!r}"
            )
            assert user_val not in {"0", "0:0", "root"}
        if name in ("mcp-comfy", "mcp-media", "mcp-onec", "mcp-eis"):
            continue
        if name == "mcp-browser":
            assert "@sha256:" in str(svc.get("image") or ""), "mcp-browser must stay digest-pinned"
        if name in ("mcp-docs", "mcp-shell"):
            env_map = _env_lookup(svc.get("environment"))
            assert env_map.get("MCP_HOST") == "0.0.0.0", (
                f"{name} bridge container must bind 0.0.0.0 inside container namespace"
            )
        ports = svc.get("ports") or []
        assert ports, f"{name} must explicitly bind loopback ports"
        for binding in ports:
            assert str(binding).startswith("127.0.0.1:"), (
                f"{name} exposes non-loopback port: {binding}"
            )


def test_mcp_host_network_sidecars_read_mcp_host_env() -> None:
    for path in SIDECARS:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        fastmcp_calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "FastMCP"
        ]
        assert len(fastmcp_calls) == 1, f"expected one FastMCP call in {path.name}"
        host_kw = next(
            (kw for kw in fastmcp_calls[0].keywords if kw.arg == "host"),
            None,
        )
        assert host_kw is not None, f"FastMCP missing host keyword in {path.name}"
        assert (
            isinstance(host_kw.value, ast.Call)
            and isinstance(host_kw.value.func, ast.Name)
            and host_kw.value.func.id == "env"
            and len(host_kw.value.args) >= 2
            and isinstance(host_kw.value.args[0], ast.Constant)
            and host_kw.value.args[0].value == "MCP_HOST"
            and isinstance(host_kw.value.args[1], ast.Constant)
            and host_kw.value.args[1].value == "127.0.0.1"
        ), f"FastMCP host must be env('MCP_HOST', '127.0.0.1') in {path.name}"


def test_mcp_servers_and_profiles_gpu2_router_and_sc117() -> None:
    servers_cfg = json.loads(SERVERS_PATH.read_text(encoding="utf-8"))
    assert int(servers_cfg["servers"]["comfy"]["timeout_ms"]) >= 600000
    assert int(servers_cfg["servers"]["eis"]["timeout_ms"]) >= 160000

    profiles_cfg = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))
    profs = profiles_cfg["profiles"]

    sc117 = profs["qwen4-35b-a3b-sc117"]
    assert sc117["gpus"] == [0]
    assert sc117["autostart"] is False
    assert sc117["kv_quant"] == "seal2"
    assert int(sc117["n_ctx"]) == 524288

    gpu2 = profs["comfyui"]
    assert gpu2["gpus"] == [2]
    assert int(gpu2["port"]) == 8180
    assert gpu2["health_path"] == "/health"


def test_default_models_profiles_respect_gpu_isolation_and_512k_policy() -> None:
    cfg = json.loads(DEFAULT_PROFILES_PATH.read_text(encoding="utf-8"))
    profs = cfg["profiles"]
    assert profs
    for pid, prof in profs.items():
        gpus = prof.get("gpus") or []
        assert 1 not in gpus, f"{pid} must never touch isolated GPU 1"
        if prof.get("backend") != "external":
            assert int(prof.get("n_ctx", 0)) >= 524288, f"{pid} n_ctx below 512K"
            ctx = prof.get("context") or {}
            assert int(ctx.get("max", 0)) >= 524288, f"{pid} context.max below 512K"


def test_agent_ui_sidebar_rows_do_not_shrink() -> None:
    ui_html = (HERE / "agent" / "ui.html").read_text(encoding="utf-8")
    idx = ui_html.index("#list .s{")
    block = ui_html[idx : ui_html.index("}", idx) + 1]
    assert "flex-shrink:0" in block.replace(" ", "")
