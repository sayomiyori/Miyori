"""Roadmap v2 Stage 2 infra tests: pyproject.toml, cross-process switch.lock, systemd/wedged registry, gateway drain timeout, _TOOL_POOL, read caps, worker keep-alive."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
from pathlib import Path
import queue
import socket
import sys
import threading
import tomllib
from types import SimpleNamespace
from typing import Any

import pytest

from agent import core, ctx_index, mcp as mcp_mod, tools
from gateway import gateway
from models import registry


def _load_script(rel_path: str, mod_name: str):
    path = Path(__file__).resolve().parent.parent / rel_path
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_pyproject_dependencies_in_project_table() -> None:
    raw = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    parsed = tomllib.loads(raw)
    proj = parsed["project"]
    assert "dependencies" in proj and isinstance(proj["dependencies"], list)
    assert any(d.startswith("fastapi") for d in proj["dependencies"])
    assert "dependencies" not in (proj.get("urls") or {})


def test_registry_switch_lock_reentrant_and_file_backed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    lock_file = tmp_path / "switch.lock"
    monkeypatch.setattr(registry, "SWITCH_LOCK_FILE", lock_file)
    with registry._switch_lock():
        assert lock_file.exists()
        with registry._switch_lock():
            assert int(getattr(registry._SWITCH_LOCK_DEPTH, "depth", 0)) == 2
        assert int(getattr(registry._SWITCH_LOCK_DEPTH, "depth", 0)) == 1
    assert int(getattr(registry._SWITCH_LOCK_DEPTH, "depth", 0)) == 0


def test_registry_switch_preserves_role_on_launch_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cat_file = tmp_path / "profiles.json"
    state_file = tmp_path / "state.json"
    lock_file = tmp_path / "state.lock"
    sw_lock = tmp_path / "switch.lock"
    cat_file.write_text(
        json.dumps({
            "policy": {"excluded_gpus": [1]},
            "defaults": {},
            "roles": {"agent": "model-a"},
            "profiles": {
                "model-a": {"backend": "command", "bin": sys.executable, "gpus": [0], "port": 19101, "args": ["-c", "pass"]},
                "model-b": {"backend": "command", "bin": sys.executable, "gpus": [0], "port": 19102, "args": ["-c", "pass"]},
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_file)
    monkeypatch.setattr(registry, "STATE", state_file)
    monkeypatch.setattr(registry, "LOCK", lock_file)
    monkeypatch.setattr(registry, "SWITCH_LOCK_FILE", sw_lock)
    monkeypatch.setattr(registry, "launch", lambda m, **kw: (_ for _ in ()).throw(registry.RegistryError("oom")))

    with pytest.raises(registry.RegistryError, match="oom"):
        registry.switch("agent", "model-b", start=True)

    # Role must remain model-a because launch failed
    assert registry.catalog()["roles"]["agent"] == "model-a"


def test_registry_marks_wedged_when_boot_timeout_terminate_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cat_file = tmp_path / "profiles.json"
    state_file = tmp_path / "state.json"
    lock_file = tmp_path / "state.lock"
    sw_lock = tmp_path / "switch.lock"
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    cat_file.write_text(
        json.dumps({
            "policy": {"excluded_gpus": [1], "boot_timeout": 0.05},
            "defaults": {},
            "roles": {},
            "profiles": {
                "slow-m": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [0],
                    "port": 19105,
                    "cwd": str(tmp_path),
                    "args": ["-c", "import time; time.sleep(10)"],
                },
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_file)
    monkeypatch.setattr(registry, "STATE", state_file)
    monkeypatch.setattr(registry, "LOCK", lock_file)
    monkeypatch.setattr(registry, "SWITCH_LOCK_FILE", sw_lock)
    monkeypatch.setattr(registry, "LOG_DIR", log_dir)
    monkeypatch.setattr(registry, "_vram_check", lambda prof: {"ok": True})
    monkeypatch.setattr(registry, "_health", lambda port: False)
    monkeypatch.setattr(registry, "_alive", lambda pid, *a: True)
    monkeypatch.setattr(registry, "_identity", lambda pid: "id-stub")
    monkeypatch.setattr(registry, "_same_process", lambda pid, ident: True)
    monkeypatch.setattr(registry, "_terminate", lambda pid, **kw: False)

    class _FakeProc:
        pid = 424242
        returncode = None

        def poll(self):
            return None

    monkeypatch.setattr(registry.subprocess, "Popen", lambda *a, **kw: _FakeProc())

    with pytest.raises(registry.RegistryError, match="marked wedged"):
        registry.launch("slow-m", wait=True)

    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["running"]["slow-m"]["pid"] == 424242
    assert saved["running"]["slow-m"]["state"] == "wedged"


def test_registry_evicts_activating_systemd_unit_and_stops_on_boot_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cat_file = tmp_path / "profiles.json"
    state_file = tmp_path / "state.json"
    lock_file = tmp_path / "state.lock"
    sw_lock = tmp_path / "switch.lock"
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    cat_file.write_text(
        json.dumps({
            "policy": {"excluded_gpus": [1], "boot_timeout": 0.05},
            "defaults": {},
            "roles": {},
            "profiles": {
                "unit-a": {"backend": "seppia", "gpus": [0], "port": 19110, "systemd_unit": "miyori-a.service"},
                "unit-b": {"backend": "seppia", "gpus": [0], "port": 19111, "systemd_unit": "miyori-b.service"},
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_file)
    monkeypatch.setattr(registry, "STATE", state_file)
    monkeypatch.setattr(registry, "LOCK", lock_file)
    monkeypatch.setattr(registry, "SWITCH_LOCK_FILE", sw_lock)
    monkeypatch.setattr(registry, "LOG_DIR", log_dir)
    monkeypatch.setattr(registry, "_vram_check", lambda prof: {"ok": True})
    monkeypatch.setattr(registry, "_health", lambda port: False)
    monkeypatch.setattr(registry, "online", lambda mid: False)
    monkeypatch.setattr(registry, "_systemd_cmd", lambda prof, action: ["systemctl", "--user", action, prof["systemd_unit"]])

    actions: list[tuple[str, str]] = []

    def _fake_run(cmd, **kw):
        act, unit = cmd[-2], cmd[-1]
        actions.append((act, unit))
        if act == "is-active" and unit == "miyori-a.service":
            return SimpleNamespace(returncode=3, stdout="activating\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(registry.subprocess, "run", _fake_run)
    monkeypatch.setattr(registry.time, "sleep", lambda s: None)

    with pytest.raises(registry.RegistryError, match="systemd unit did not become healthy"):
        registry.launch("unit-b", wait=True)

    # unit-a was evicted even though online() was False (it was activating), and unit-b was stopped on boot timeout
    assert ("stop", "miyori-a.service") in actions
    assert ("start", "miyori-b.service") in actions
    assert ("stop", "miyori-b.service") in actions


def test_gateway_pump_times_out_on_stalled_drain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway, "WRITE_TIMEOUT", 0.08)

    class _FakeReader:
        def __init__(self) -> None:
            self.sent = False

        async def read(self, n: int) -> bytes:
            if not self.sent:
                self.sent = True
                return b"payload"
            return b""

    class _StalledWriter:
        def can_write_eof(self) -> bool:
            return False

        def write(self, data: bytes) -> None:
            pass

        async def drain(self) -> None:
            await asyncio.sleep(5.0)

    async def _run():
        await asyncio.wait_for(gateway.pump(_FakeReader(), _StalledWriter()), timeout=1.0)

    asyncio.run(_run())


def test_core_tool_pool_preserves_contextvars_and_uses_dedicated_threads() -> None:
    async def _run():
        tok = ctx_index.set_ctx_scope(owner="pool_user", session_id="s-pool")
        try:
            def _probe() -> tuple[str, str]:
                return threading.current_thread().name, str(ctx_index.current_ctx_scope().get("owner"))

            tname, owner = await core._run_in_tool_pool(_probe)
            assert tname.startswith("miyori-tool")
            assert owner == "pool_user"
        finally:
            ctx_index.reset_ctx_scope(tok)

    asyncio.run(_run())


def test_read_file_and_comfy_upscale_and_mcp_stdio_caps(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 1. tools.read_file refuses files exceeding _MAX_READ_FILE_BYTES
    monkeypatch.setattr(tools, "WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_MAX_READ_FILE_BYTES", 128)
    big = tmp_path / "big.txt"
    big.write_bytes(b"A" * 200)
    res_big = tools.read_file("big.txt")
    assert res_big["ok"] is False
    assert "too large" in res_big["error"]

    small = tmp_path / "small.txt"
    small.write_text("line1\nline2\nline3\n", encoding="utf-8")
    res_ok = tools.read_file("small.txt", offset=1, limit=1)
    assert res_ok["ok"] is True
    assert res_ok["total_lines"] == 3
    assert "2: line2" in res_ok["content"]

    # 2. comfy_srv.upscale_image refuses inputs over _MAX_UPSCALE_INPUT_BYTES
    import types

    if importlib.util.find_spec("mcp") is None:
        class _DummyFastMCP:
            def __init__(self, *a, **kw) -> None:
                pass

            def tool(self, *a, **kw):
                return lambda fn: fn

            def run(self, *a, **kw) -> None:
                pass

        mcp_pkg = types.ModuleType("mcp")
        mcp_srv_pkg = types.ModuleType("mcp.server")
        mcp_fast = types.ModuleType("mcp.server.fastmcp")
        mcp_fast.FastMCP = _DummyFastMCP  # type: ignore[attr-defined]
        mcp_fast.Image = None  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "mcp", mcp_pkg)
        monkeypatch.setitem(sys.modules, "mcp.server", mcp_srv_pkg)
        monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", mcp_fast)

    mcp_root = str(Path(__file__).resolve().parent.parent / "config" / "mcp")
    if mcp_root not in sys.path:
        sys.path.insert(0, mcp_root)
    sys.modules.pop("miyori_mcp.comfy_srv", None)
    comfy_mod = importlib.import_module("miyori_mcp.comfy_srv")
    monkeypatch.setattr(comfy_mod, "_MAX_UPSCALE_INPUT_BYTES", 64)
    monkeypatch.setattr(comfy_mod, "_resolve_media_input", lambda p: big)
    raw_up = comfy_mod.upscale_image("big.txt")
    parsed_up = json.loads(raw_up)
    assert parsed_up["ok"] is False
    assert "25 MiB" in parsed_up["error"]

    # 3. McpServer._reader aborts oversized stdio JSON-RPC line instead of buffering unbounded RAM
    monkeypatch.setattr(mcp_mod, "_MAX_HTTP_RESPONSE_BYTES", 64)
    srv = mcp_mod.McpServer(name="stdio-cap", command="dummy")
    waiter: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=1)
    fake_proc = SimpleNamespace(stdout=io.StringIO("{" + ("x" * 200) + "}\n"))
    srv.proc = fake_proc  # type: ignore[assignment]
    srv._waiters[1] = waiter
    srv._reader(fake_proc)  # type: ignore[arg-type]
    assert srv._closed_eof is True
    assert "exceeded 64 bytes" in srv._err
    assert waiter.get_nowait() is None


def test_studioflow_worker_413_sets_connection_close() -> None:
    sf = _load_script("bin/miyori-studioflow-worker.py", "_test_sf_s2")
    eng = sf._StudioFlowEngine(preferred_gpu="cpu")
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), sf._make_handler(eng))
    server.daemon_threads = True
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=3.0) as sock:
            sock.sendall(
                b"POST /process HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Content-Length: 999999999\r\n"
                b"Connection: keep-alive\r\n\r\n"
            )
            resp = sock.recv(4096).decode("latin-1", "replace")
            assert "413" in resp.splitlines()[0]
            assert "connection: close" in resp.lower()
    finally:
        server.shutdown()
        server.server_close()
