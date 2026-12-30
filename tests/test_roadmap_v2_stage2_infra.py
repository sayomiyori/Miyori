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
    assert proj.get("license") == {"text": "Apache-2.0"}
    assert "license-files" not in proj
    assert parsed["build-system"]["requires"] == ["setuptools>=68"]
    assert "License :: OSI Approved :: Apache Software License" in proj.get("classifiers", [])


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
    stopped_units: set[str] = set()

    def _fake_run(cmd, **kw):
        act, unit = cmd[-2], cmd[-1]
        actions.append((act, unit))
        if act == "stop":
            stopped_units.add(unit)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if act == "is-active" and unit == "miyori-a.service":
            state = "inactive\n" if unit in stopped_units else "activating\n"
            return SimpleNamespace(returncode=3, stdout=state, stderr="")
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


def test_gateway_close_writer_aborts_on_stall_and_handle_acquired_catches_drain_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aborted = False

    class _FakeTransport:
        def abort(self) -> None:
            nonlocal aborted
            aborted = True

    class _HangingWriter:
        transport = _FakeTransport()

        def close(self) -> None:
            pass

        async def wait_closed(self) -> None:
            await asyncio.sleep(5.0)

    # _close_writer must not hang forever; it aborts transport after 1s timeout
    asyncio.run(asyncio.wait_for(gateway._close_writer(_HangingWriter()), timeout=2.5))
    assert aborted is True

    # _handle_acquired catches TimeoutError from stalled upstream drain without leaking exception
    monkeypatch.setattr(gateway, "WRITE_TIMEOUT", 0.05)

    class _FakeClientReader:
        async def readuntil(self, sep: bytes) -> bytes:
            return b"GET /hub/health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"

        async def read(self, n: int) -> bytes:
            return b""

    class _FakeWriter:
        def __init__(self, *, stall_drain: bool = False) -> None:
            self.stall_drain = stall_drain
            self.closed = False

        def get_extra_info(self, name: str, default: Any = None) -> Any:
            return ("127.0.0.1", 55555) if name == "peername" else default

        def write(self, data: bytes) -> None:
            pass

        async def drain(self) -> None:
            if self.stall_drain:
                await asyncio.sleep(5.0)

        def close(self) -> None:
            self.closed = True

        async def wait_closed(self) -> None:
            pass

    up_writer = _FakeWriter(stall_drain=True)
    cli_writer = _FakeWriter(stall_drain=False)

    async def _fake_open_conn(host: str, port: int):
        return _FakeClientReader(), up_writer

    monkeypatch.setattr(gateway.asyncio, "open_connection", _fake_open_conn)
    asyncio.run(asyncio.wait_for(gateway._handle_acquired(_FakeClientReader(), cli_writer), timeout=1.5))
    assert up_writer.closed is True
    assert cli_writer.closed is True


def test_registry_switch_releases_lock_during_boot_and_switch_lock_timeout(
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
                "model-a": {"backend": "command", "bin": sys.executable, "gpus": [0], "port": 19121, "args": ["-c", "pass"]},
                "model-b": {"backend": "command", "bin": sys.executable, "gpus": [0], "port": 19122, "args": ["-c", "pass"]},
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_file)
    monkeypatch.setattr(registry, "STATE", state_file)
    monkeypatch.setattr(registry, "LOCK", lock_file)
    monkeypatch.setattr(registry, "SWITCH_LOCK_FILE", sw_lock)

    # During launch() inside switch(), _switch_lock() must NOT already be held
    observed_depth: list[int] = []

    def _spy_launch(model: str, **kw):
        observed_depth.append(int(getattr(registry._SWITCH_LOCK_DEPTH, "depth", 0)))
        return {"ok": True, "model": model, "pid": 1234}

    monkeypatch.setattr(registry, "launch", _spy_launch)
    res = registry.switch("agent", "model-b", start=True)
    assert res["ok"] is True
    assert observed_depth == [0]
    assert registry.catalog()["roles"]["agent"] == "model-b"

    # _switch_lock() times out via _SWITCH_LOCK.acquire(timeout=...) when held by another thread
    monkeypatch.setattr(registry, "SWITCH_LOCK_TIMEOUT", 0.08)
    entered = threading.Event()
    release = threading.Event()

    def _holder() -> None:
        with registry._switch_lock():
            entered.set()
            release.wait(timeout=5.0)

    t = threading.Thread(target=_holder, daemon=True)
    t.start()
    assert entered.wait(timeout=2.0)
    try:
        with pytest.raises(registry.RegistryError, match="timed out waiting for switch lock"):
            with registry._switch_lock():
                pass
    finally:
        release.set()
        t.join(timeout=2.0)


def test_registry_wedged_state_handling_status_and_systemd_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import subprocess as _sp

    cat_file = tmp_path / "profiles.json"
    state_file = tmp_path / "state.json"
    lock_file = tmp_path / "state.lock"
    sw_lock = tmp_path / "switch.lock"
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    cat_file.write_text(
        json.dumps({
            "policy": {"excluded_gpus": [1], "boot_timeout": 10},
            "defaults": {},
            "roles": {},
            "profiles": {
                "w-model": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [0],
                    "port": 19131,
                    "cwd": str(tmp_path),
                    "args": ["-c", "pass"],
                },
                "u-model": {
                    "backend": "seppia",
                    "gpus": [0],
                    "port": 19132,
                    "systemd_unit": "miyori-u.service",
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
    monkeypatch.setattr(registry, "online", lambda mid: False)
    monkeypatch.setattr(registry, "gpus", lambda: [])

    # 1. stop() marks state as "wedged" when _terminate returns False, and status() exposes "state"
    state_file.write_text(
        json.dumps({"running": {"w-model": {"pid": 77777, "port": 19131, "state": "running", "identity": {"start": 999}}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "_alive", lambda pid, *a: pid == 77777)
    monkeypatch.setattr(registry, "_same_process", lambda pid, ident: pid == 77777 and ident == {"start": 999})
    monkeypatch.setattr(registry, "_terminate", lambda pid, **kw: False)

    stop_res = registry.stop("w-model")
    assert stop_res["ok"] is False
    cards = {c["id"]: c for c in registry.status()["models"]}
    assert cards["w-model"]["state"] == "wedged"

    # 2. launch() on a wedged process tries to terminate and raises if termination still fails
    with pytest.raises(registry.RegistryError, match="is wedged and could not be terminated"):
        registry.launch("w-model", wait=False)

    # Clear wedged w-model before testing systemd unit lifecycle on u-model
    state_file.write_text(json.dumps({"running": {}}), encoding="utf-8")

    # 3. systemctl TimeoutExpired is caught cleanly on start and stop
    monkeypatch.setattr(
        registry,
        "_systemd_cmd",
        lambda prof, action: ["systemctl", "--user", action, prof["systemd_unit"]] if prof.get("systemd_unit") else None,
    )

    def _timeout_run(cmd, **kw):
        if cmd[-2] == "is-active":
            return SimpleNamespace(returncode=3, stdout="inactive\n", stderr="")
        raise _sp.TimeoutExpired(cmd=cmd, timeout=20)

    monkeypatch.setattr(registry.subprocess, "run", _timeout_run)
    with pytest.raises(registry.RegistryError, match="systemctl start failed"):
        registry.launch("u-model", wait=True)
    stop_to = registry.stop("u-model")
    assert stop_to["ok"] is False
    assert "timed out" in stop_to["error"].lower()

    # 4. systemd boot loop breaks early after grace period when unit becomes inactive
    mono_clk = [0.0]

    def _advancing_monotonic() -> float:
        mono_clk[0] += 1.0
        return mono_clk[0]

    monkeypatch.setattr(registry.time, "monotonic", _advancing_monotonic)
    monkeypatch.setattr(registry.time, "sleep", lambda _s: None)

    def _exited_run(cmd, **kw):
        if cmd[-2] == "start":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=3, stdout="failed\n", stderr="")

    monkeypatch.setattr(registry.subprocess, "run", _exited_run)
    with pytest.raises(registry.RegistryError, match="exited before becoming healthy"):
        registry.launch("u-model", wait=True)

    # 5. stop() fails if systemd unit stays active after stop wait
    fake_clock = [100.0]

    def _advancing_time() -> float:
        fake_clock[0] += 6.0
        return fake_clock[0]

    monkeypatch.setattr(registry.time, "time", _advancing_time)
    monkeypatch.setattr(
        registry.subprocess,
        "run",
        lambda cmd, **kw: SimpleNamespace(
            returncode=0,
            stdout="active\n" if cmd[-2] == "is-active" else "",
            stderr="",
        ),
    )
    stuck_stop = registry.stop("u-model")
    assert stuck_stop["ok"] is False
    assert "did not stop within timeout" in stuck_stop["error"]


def test_studioflow_gpu0_exclusion_uuid_fail_closed_and_http_framing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sf = _load_script("bin/miyori-studioflow-worker.py", "_test_sf_r2")
    gb = 1024 * 1024 * 1024

    # 1. Fail closed on UUID or negative tokens in CUDA_VISIBLE_DEVICES
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "GPU-deadbeef-0000")
    assert sf._visible_physical_gpu_ids() == []
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "-1")
    assert sf._visible_physical_gpu_ids() == []
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)

    # 2. GPU 0 excluded by default in both explicit "0" and "auto" modes; explicit VRAM check enforced
    fake_torch_low_gpu2 = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            device_count=lambda: 3,
            mem_get_info=lambda idx: (
                (20 * gb, 24 * gb) if idx in (0, 1) else (500 * 1024 * 1024, 24 * gb)
            ),
        )
    )
    assert sf._pick_device(fake_torch_low_gpu2, "0", 2500) == "cpu"
    assert sf._pick_device(fake_torch_low_gpu2, "auto", 2500) == "cpu"
    assert sf._pick_device(fake_torch_low_gpu2, "2", 2500) == "cpu"
    assert sf._pick_device(fake_torch_low_gpu2, "0", 2500, allow_gpu0=True) == "cuda:0"

    # 3. Transfer-Encoding and duplicate Content-Length return 400 with Connection: close
    eng = sf._StudioFlowEngine(preferred_gpu="cpu")
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), sf._make_handler(eng))
    server.daemon_threads = True
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        for req_bytes in (
            b"POST /process HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
            b"POST /process HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
        ):
            with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=3.0) as sock:
                sock.sendall(req_bytes)
                resp = sock.recv(4096).decode("latin-1", "replace")
                assert "400" in resp.splitlines()[0]
                assert "connection: close" in resp.lower()
    finally:
        server.shutdown()
        server.server_close()


def test_ctx_index_tool_refuses_oversized_file_and_mcp_utf8_stderr_caps(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 1. ctx_index_tool returns error when read_file refuses oversized file (no read_text fallback)
    monkeypatch.setattr(tools, "WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_active_local_root", lambda: tmp_path)
    monkeypatch.setattr(tools, "_remote_ctx", lambda: None)
    monkeypatch.setattr(tools, "_MAX_READ_FILE_BYTES", 64)
    big = tmp_path / "huge.log"
    big.write_bytes(b"X" * 200)
    res = tools.ctx_index_tool("huge.log")
    assert res["ok"] is False
    assert "too large" in res["error"] or "exceeded" in res["error"]

    # 2. McpServer._reader enforces UTF-8 byte cap on multi-byte characters AND binary .buffer streams
    monkeypatch.setattr(mcp_mod, "_MAX_HTTP_RESPONSE_BYTES", 64)
    srv = mcp_mod.McpServer(name="utf8-cap", command="dummy")
    # 30 euro symbols = 30 chars (under 64 chars) but 90 UTF-8 bytes (over 64 bytes)
    fake_proc = SimpleNamespace(stdout=io.StringIO('{"a":"' + ("\u20ac" * 30) + '"}\n'))
    srv.proc = fake_proc  # type: ignore[assignment]
    srv._reader(fake_proc)  # type: ignore[arg-type]
    assert srv._closed_eof is True
    assert "exceeded 64 bytes" in srv._err

    # 3. McpServer._stderr reads in bounded 4096-char chunks
    read_sizes: list[int] = []

    class _SpyStderr:
        def __init__(self) -> None:
            self._done = False

        def readline(self, limit: int = -1) -> str:
            read_sizes.append(limit)
            if self._done:
                return ""
            self._done = True
            return "err-line\n"

        def close(self) -> None:
            pass

    srv2 = mcp_mod.McpServer(name="stderr-cap", command="dummy")
    srv2._stderr(SimpleNamespace(stderr=_SpyStderr()))  # type: ignore[arg-type]
    assert read_sizes and all(sz == 4096 for sz in read_sizes)
    assert "err-line" in srv2._err


def test_app_auth_openai_offloaded_and_tool_pool_resilient(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient
    from agent import app as agent_app

    # 1. auth_openai in v1_models runs on a worker thread, not the event loop thread
    loop_threads: list[int] = []
    auth_threads: list[int] = []

    orig_v1_models = agent_app.v1_models

    def _spy_auth_openai(request):
        auth_threads.append(threading.get_ident())
        return "api"

    monkeypatch.setattr(agent_app, "auth_openai", _spy_auth_openai)

    async def _run_v1():
        loop_threads.append(threading.get_ident())
        fake_req = SimpleNamespace(headers={})
        resp = await orig_v1_models(fake_req)  # type: ignore[arg-type]
        assert resp.status_code == 200

    asyncio.run(_run_v1())
    assert len(auth_threads) == 1
    assert auth_threads[0] != loop_threads[0]

    # 2. MIYORI_TOOL_WORKERS empty/invalid parses safely and pool recreates after shutdown
    monkeypatch.setenv("MIYORI_TOOL_WORKERS", "")
    core._shutdown_tool_pool()
    res = asyncio.run(core._run_in_tool_pool(lambda: "ok-after-shutdown"))
    assert res == "ok-after-shutdown"
    # Verify TestClient lifespan cleanly shuts down and subsequent tool pool calls still work
    with TestClient(agent_app.app):
        pass
    assert asyncio.run(core._run_in_tool_pool(lambda: "ok-after-lifespan")) == "ok-after-lifespan"
