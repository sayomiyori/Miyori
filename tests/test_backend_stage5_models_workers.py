"""Stage 5 backend hardening regression tests: GPU 1 isolation, registry locks/races, workers & misc."""
from __future__ import annotations

import importlib.util
from io import BytesIO
import json
from pathlib import Path
import sys

import pytest

from models import registry


def _load_script(rel_path: str, name: str):
    path = Path(__file__).resolve().parents[1] / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_gpu1_exclusion_policy_and_zombie_reap(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    cat_file = models_dir / "profiles.json"
    cat_file.write_text(
        json.dumps({
            "policy": {"evict": True, "reserve_mib": 0, "boot_timeout": 5, "excluded_gpus": [1]},
            "defaults": {"backend": "command"},
            "roles": {},
            "profiles": {
                "safe-gpu0": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [0],
                    "port": 19101,
                    "args": ["-c", "pass"],
                },
                "rogue-gpu1": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [1],
                    "port": 19102,
                    "autostart": True,
                    "args": ["-c", "pass"],
                },
                "optin-gpu1": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [0, 1],
                    "port": 19104,
                    "autostart": False,
                    "args": ["-c", "pass"],
                },
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.delenv("MIYORI_EXCLUDED_GPUS", raising=False)
    monkeypatch.setattr(registry, "CATALOG", cat_file)
    monkeypatch.setattr(registry, "STATE", models_dir / "state.json")
    monkeypatch.setattr(registry, "LOCK", models_dir / "state.lock")
    monkeypatch.setattr(registry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(registry, "ROOT", tmp_path)

    assert registry.excluded_gpus() == {1}

    # upsert_profile rejects GPU 1
    with pytest.raises(registry.RegistryError, match="GPU 1 is excluded"):
        registry.upsert_profile("bad-edit", {"backend": "llamacpp", "gpus": [0, 1], "port": 19103})

    # launch refuses GPU 1 even if hand-edited in profiles.json (both autostart and inactive opt-in)
    with pytest.raises(registry.RegistryError, match="GPU 1 is excluded"):
        registry.launch("rogue-gpu1", wait=False)
    with pytest.raises(registry.RegistryError, match="GPU 1 is excluded"):
        registry.launch("optin-gpu1", wait=False)

    # switch_check flags autostart GPU 1 in problems and inactive unbound opt-in GPU 1 in notes
    chk = registry.switch_check()
    assert chk["ok"] is False
    assert any("rogue-gpu1" in p and "GPU 1" in p for p in chk["problems"])
    assert any("optin-gpu1" in n and "GPU 1" in n for n in chk["notes"])
    assert not any("optin-gpu1" in p for p in chk["problems"])

    # status exposes excluded_gpus for Hub UI lock
    st = registry.status()
    assert st["excluded_gpus"] == [1]

    # _alive_posix reaps zombie before returning False
    reaped: list[int] = []
    monkeypatch.setattr(registry, "_proc_state", lambda pid: "Z")
    monkeypatch.setattr(registry, "_reap", lambda pid: reaped.append(pid))
    assert registry._alive_posix(4242) is False
    assert reaped == [4242]


def test_bg_worker_skips_gpu1_enforces_pixel_cap_and_handler_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    if importlib.util.find_spec("numpy") is None or importlib.util.find_spec("PIL") is None:
        pytest.skip("numpy or Pillow not installed in this interpreter")
    from PIL import Image

    bg = _load_script("bin/miyori-bg-worker.py", "_test_bg_worker_s5")

    class FakeCuda:
        @staticmethod
        def is_available() -> bool:
            return True

        @staticmethod
        def device_count() -> int:
            return 3

        @staticmethod
        def mem_get_info(idx: int) -> tuple[int, int]:
            # GPU 1 has the most free VRAM, yet must be skipped unless MIYORI_BG_ALLOW_GPU1=1
            mib = {0: 4000, 1: 22000, 2: 6000}[idx]
            return mib * 1024 * 1024, 24576 * 1024 * 1024

    class FakeTorch:
        cuda = FakeCuda()

    monkeypatch.delenv("MIYORI_BG_ALLOW_GPU1", raising=False)
    assert bg._BgEngine._pick_device(FakeTorch, 2500) == "cuda:2"

    monkeypatch.setenv("MIYORI_BG_ALLOW_GPU1", "1")
    assert bg._BgEngine._pick_device(FakeTorch, 2500) == "cuda:1"

    # Pixel cap rejects oversized dimensions before decoding full bitmap
    monkeypatch.setattr(bg, "_MAX_IMAGE_PIXELS", 100)
    buf = BytesIO()
    Image.new("RGB", (20, 20), (10, 20, 30)).save(buf, format="PNG")
    eng = bg._BgEngine("fake/model", 60, 512)
    with pytest.raises(ValueError, match="pixel safety limit"):
        bg.remove_background_bytes(eng, buf.getvalue())

    handler_cls = bg._make_handler(eng)
    assert handler_cls.timeout == 30


def test_hub_test_runs_bounded_and_excluded_gpu_locked_in_html(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from hub import app as hub_app

    db_path = tmp_path / "bench.sqlite"
    monkeypatch.setattr(hub_app, "DB", db_path)
    monkeypatch.setattr(hub_app, "_INITIALIZED_DBS", set())
    for i in range(15):
        hub_app.store_tests("demo-m", [{"id": f"t{i}", "ok": True, "wall_s": 0.1}])
    bounded = hub_app.test_runs("demo-m", limit=5)
    assert len(bounded) == 5
    assert "excluded_gpus" in hub_app.PAGE
    assert "(locked)" in hub_app.PAGE


def test_registry_lock_reentrancy_concurrent_launch_single_spawn_and_expected_pid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import socket
    import threading
    import time

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        free_port = int(s.getsockname()[1])

    stub_script = tmp_path / "slow_boot_srv.py"
    stub_script.write_text(
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "import sys, time\n"
        "port = int(sys.argv[1])\n"
        "time.sleep(0.35)\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_GET(self):\n"
        "        self.send_response(200); self.end_headers(); self.wfile.write(b'{\"status\":\"ok\"}')\n"
        "HTTPServer(('127.0.0.1', port), H).serve_forever()\n",
        encoding="utf-8",
    )

    cat_file = models_dir / "profiles.json"
    cat_file.write_text(
        json.dumps({
            "policy": {"evict": False, "reserve_mib": 0, "boot_timeout": 10, "excluded_gpus": [1]},
            "defaults": {},
            "roles": {},
            "profiles": {
                "slow-cmd": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [0],
                    "port": free_port,
                    "args": [str(stub_script), str(free_port)],
                }
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.delenv("MIYORI_EXCLUDED_GPUS", raising=False)
    monkeypatch.setattr(registry, "CATALOG", cat_file)
    monkeypatch.setattr(registry, "STATE", models_dir / "state.json")
    monkeypatch.setattr(registry, "LOCK", models_dir / "state.lock")
    monkeypatch.setattr(registry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(registry, "ROOT", tmp_path)

    # 1. Nested _lock() in the same thread must be reentrant (no self-deadlock on Windows msvcrt)
    with registry._lock():
        with registry._lock():
            assert registry.STATE.parent.is_dir()

    # 2. Two concurrent launch() calls spawn only ONE subprocess and both succeed with same pid
    spawns: list[int] = []
    real_popen = registry.subprocess.Popen

    def counting_popen(*args, **kwargs):
        p = real_popen(*args, **kwargs)
        spawns.append(p.pid)
        return p

    monkeypatch.setattr(registry.subprocess, "Popen", counting_popen)
    results: list[dict] = []
    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def _caller() -> None:
        try:
            barrier.wait(timeout=3.0)
            results.append(registry.launch("slow-cmd", evict=False, wait=True))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=_caller)
    t2 = threading.Thread(target=_caller)
    t1.start()
    t2.start()
    t1.join(timeout=15.0)
    t2.join(timeout=15.0)

    try:
        assert not errors, errors
        assert len(results) == 2
        assert len(spawns) == 1
        assert results[0]["pid"] == spawns[0] and results[1]["pid"] == spawns[0]

        # 3. _forget with wrong expected_pid must NOT wipe out live record
        registry._forget("slow-cmd", expected_pid=spawns[0] + 99999)
        assert "slow-cmd" in registry.running()
    finally:
        registry.stop("slow-cmd")
        time.sleep(0.1)


def test_studioflow_sr_downscale_numeric_validation_and_external_port_collision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import base64
    from http.server import ThreadingHTTPServer
    import threading
    import urllib.error
    import urllib.request

    # 1. Production profiles.json moves inactive qwen3-asr off 8190 to 8193
    repo_profiles = json.loads(
        (Path(__file__).resolve().parents[1] / "config" / "miyori" / "profiles.json").read_text(encoding="utf-8")
    )
    assert repo_profiles["profiles"]["qwen3-asr"]["port"] == 8193
    assert repo_profiles["profiles"]["qwen3-asr"]["base"] == "http://127.0.0.1:8193"

    # 2. registry.switch_check() detects loopback port collision between external and local profiles
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    cat_file = models_dir / "profiles.json"
    cat_file.write_text(
        json.dumps({
            "policy": {"excluded_gpus": [1]},
            "defaults": {},
            "roles": {},
            "profiles": {
                "ext-svc": {
                    "backend": "external",
                    "base": "http://127.0.0.1:19222",
                    "gpus": [2],
                    "context": {"default": 0, "max": 0},
                },
                "local-svc": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [0],
                    "port": 19222,
                    "args": ["-c", "pass"],
                },
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_file)
    chk = registry.switch_check()
    assert chk["ok"] is False
    assert any("port 19222" in p for p in chk["problems"])

    # 3. StudioFlow worker: timeout, revision env, invalid numeric casts return 400, and pre-SR downscale
    pinned_rev = "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setenv("MIYORI_BG_REVISION", pinned_rev)
    sf = _load_script("bin/miyori-studioflow-worker.py", "_test_studioflow_s5")
    eng = sf._StudioFlowEngine(preferred_gpu="cpu")
    assert eng.birefnet_revision == pinned_rev
    handler_cls = sf._make_handler(eng)
    assert handler_cls.timeout == 30

    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        bad_payload = json.dumps({
            "track": "realplksr",
            "matting": "birefnet",
            "image_b64": base64.b64encode(b"not-used").decode("ascii"),
            "target_size": "not-an-int",
        }).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{srv.server_address[1]}/process",
            data=bad_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(req, timeout=3.0)
        assert exc_info.value.code == 400
    finally:
        srv.shutdown()
        srv.server_close()

    if importlib.util.find_spec("PIL") is not None:
        from PIL import Image

        big = Image.new("RGBA", (4000, 3000), (120, 120, 120, 255))
        capped = sf._downscale_for_sr(big, 2048)
        assert max(capped.size) <= 1024
        # Pixel bomb check
        monkeypatch.setattr(sf, "_MAX_IMAGE_PIXELS", 100)
        eng.studioflow_root = tmp_path
        from io import BytesIO

        buf = BytesIO()
        Image.new("RGB", (20, 20), (1, 2, 3)).save(buf, format="PNG")
        with pytest.raises(ValueError, match="pixel safety limit"):
            eng.process_image(buf.getvalue(), track="realplksr")


def test_onec_chunked_comfy_image_path_gateway_and_traceproxy_hardening(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import asyncio
    import types
    from fastapi.testclient import TestClient

    if importlib.util.find_spec("mcp") is None:
        class _DummyFastMCP:
            def __init__(self, *a, **kw) -> None:
                pass

            def tool(self, *a, **kw):
                return lambda fn: fn

            def run(self, *a, **kw) -> None:
                pass

        mcp_pkg = types.ModuleType("mcp")
        mcp_srv = types.ModuleType("mcp.server")
        mcp_fast = types.ModuleType("mcp.server.fastmcp")
        mcp_fast.FastMCP = _DummyFastMCP  # type: ignore[attr-defined]
        mcp_fast.Image = None  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "mcp", mcp_pkg)
        monkeypatch.setitem(sys.modules, "mcp.server", mcp_srv)
        monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", mcp_fast)

    from config.mcp.miyori_mcp import comfy_srv, onec_srv
    from gateway import gateway
    from traceproxy import aggregator, trace_proxy

    # 1. onec_srv chunked decoding + locked token resolution
    chunked = b"5\r\nhello\r\n6;ext=1\r\n world\r\n0\r\n\r\n"
    assert onec_srv.OnecReaderBridge._decode_chunked_http_body(chunked) == b"hello world"
    with pytest.raises(RuntimeError, match="exceeded"):
        onec_srv.OnecReaderBridge._decode_chunked_http_body(chunked, max_bytes=4)

    bridge = onec_srv.OnecReaderBridge()
    bridge._index_rows(
        [{"код": "00-1", "товар": "Gloves", "артикул": "ART1", "product": "11111111-1111-1111-1111-111111111111", "id": "22222222-2222-2222-2222-222222222222", "вариант": "L"}],
        source="snapshot",
    )
    resolved, unresolved = bridge.resolve_product_tokens("00-1,MISSING")
    assert resolved == ["11111111-1111-1111-1111-111111111111"]
    assert unresolved == ["MISSING"]

    # 2. comfy_srv explicitly fails when unsupported non-empty image_path is passed
    img_res = json.loads(comfy_srv.gen_image(prompt="cat", image_path="ref.png"))
    assert img_res["ok"] is False and "image_path" in img_res["error"]
    vid_res = json.loads(comfy_srv.gen_video(prompt="cat", image_path="ref.png"))
    assert vid_res["ok"] is False and "image_path" in vid_res["error"]

    # 3. gateway constants, per-loop semaphore, and idle timeout in pump()
    assert gateway.MAX_CONNS == 256
    assert gateway.IDLE_TIMEOUT == 600.0
    assert gateway.WS_CLOSE_DRAIN_S == 2.0

    class HangingReader:
        async def read(self, n: int) -> bytes:
            await asyncio.sleep(5.0)
            return b""

    class DummyWriter:
        def can_write_eof(self) -> bool:
            return False

        def write(self, data: bytes) -> None:
            pass

        async def drain(self) -> None:
            pass

    asyncio.run(gateway.pump(HangingReader(), DummyWriter(), idle_timeout=0.05))

    # 4. traceproxy: skip tail on tool_calls / response_format, block bad passthrough paths, cap body 413
    assert trace_proxy._should_skip_tail({"response_format": {"type": "json_object"}}) is True
    assert trace_proxy._should_skip_tail({}, has_tool_calls=True) is True
    assert trace_proxy._should_skip_tail({}, finish="tool_calls") is True
    assert trace_proxy._should_skip_tail({"response_format": {"type": "text"}}) is False
    assert "x-forwarded-for" in trace_proxy._STRIPPED_HEADERS

    with TestClient(trace_proxy.app) as cli:
        assert cli.get("/etc/passwd").status_code == 404
        assert cli.get("/v1/../secret").status_code == 404
        r413 = cli.post(
            "/v1/chat/completions",
            headers={"Content-Length": str(trace_proxy.MAX_BODY_BYTES + 1024)},
            content=b"{}",
        )
        assert r413.status_code == 413

    # 5. aggregator refresh_registry cooldown deduplicates concurrent refresh stampedes
    calls = 0

    class FakeResp:
        status_code = 200

        def json(self):
            return {"data": [{"id": "m1"}]}

    class FakeClient:
        is_closed = False

        async def get(self, *a, **kw):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.05)
            return FakeResp()

        async def aclose(self):
            pass

    monkeypatch.setattr(aggregator, "UPSTREAMS", [{"base": "http://127.0.0.1:19999", "token": ""}])
    monkeypatch.setattr(aggregator, "_registry", {})
    monkeypatch.setattr(aggregator, "_registry_at", 0.0)
    monkeypatch.setattr(aggregator, "_last_refresh_attempt_at", 0.0)
    monkeypatch.setattr(aggregator, "_REFRESH_COOLDOWN_S", 5.0)
    monkeypatch.setattr(aggregator, "_shared_client", lambda trust_env: (FakeClient(), False))

    async def _run_concurrent_refresh():
        await asyncio.gather(
            aggregator.refresh_registry(force=True),
            aggregator.refresh_registry(force=True),
            aggregator.refresh_registry(force=True),
        )

    asyncio.run(_run_concurrent_refresh())
    assert calls == 1


def test_windows_compat_observability_prometheus_and_bench_env_checks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from agent import observability, status_report, telemetry, tools as agent_tools

    # 1. agent/tools.py pure-Python grep fallback when rg & grep are missing
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "sample.py").write_text("alpha = 1\nneedle_token = 42\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", ws)
    monkeypatch.setattr(agent_tools, "_active_local_root", lambda: ws)
    monkeypatch.setattr(agent_tools, "_allowed_local_roots", lambda: None)
    monkeypatch.setattr(agent_tools, "_remote_ctx", lambda: None)

    def _missing(*a, **kw):
        raise FileNotFoundError("no binary")

    monkeypatch.setattr(agent_tools.subprocess, "run", _missing)
    gres = agent_tools.grep("needle_token", ".", "*.py", 10)
    assert gres["ok"] is True and gres["matches"] == 1 and "needle_token" in gres["content"]

    # 2. status_report _safe_tz fallback and right-to-left CSV parsing with commas in GPU name
    tz_msk = status_report._safe_tz("Europe/Moscow")
    assert tz_msk is not None
    tz_fallback = status_report._safe_tz("No/Such_Zone_123")
    assert tz_fallback.utcoffset(None).total_seconds() == 0

    class FakeProc:
        stdout = "0, NVIDIA RTX 3090, Rev A, 10240, 24576\n"
        returncode = 0

    monkeypatch.setattr(status_report.subprocess, "run", lambda *a, **kw: FakeProc())
    glines = status_report.gpu_lines()
    assert len(glines) == 1 and "NVIDIA RTX 3090, Rev A" in glines[0] and "10.00 free" in glines[0]

    # 3. miyori-device Windows shlex quote stripping & 4 MiB write_file cap
    dev = _load_script("bin/miyori-device.py", "_test_miyori_device_s5")
    assert dev._split_command_argv('python -c "print(1)"', is_windows=True) == ["python", "-c", "print(1)"]
    big_res = dev.execute_command(
        tmp_path,
        {"action": "write_file", "params": {"path": "huge.txt", "content": "x" * (dev.MAX_WRITE_BYTES + 16)}},
        allow_write=True,
    )
    assert big_res["ok"] is False and "limit" in big_res["error"]

    # 4. observability JSONL rotation at threshold & bounded exporter pool
    log_file = tmp_path / "turns.jsonl"
    monkeypatch.setenv("MIYORI_TURN_LOG", str(log_file))
    monkeypatch.setattr(observability, "_MAX_TURN_LOG_BYTES", 64)
    observability.record_turn_span(
        turn_id="t1", session_id="s1", owner="admin", model="m1", status="completed", steps=1, async_otlp=False
    )
    observability.record_turn_span(
        turn_id="t2", session_id="s1", owner="admin", model="m1", status="completed", steps=1, async_otlp=False
    )
    assert log_file.is_file()
    assert (tmp_path / "turns.jsonl.1").is_file()

    # 5. telemetry Prometheus label escaping for backslash, quote, newline
    escaped = telemetry._escape_prom_label('GPU\\0 "Fast"\nLine2')
    assert escaped == 'GPU\\\\0 \\"Fast\\"\\nLine2'
    prom = telemetry.format_prometheus({"gpus": [{"index": 0, "name": 'RTX\\3090 "A"\nB', "used_mib": 1, "total_mib": 2}]})
    assert 'name="RTX\\\\3090 \\"A\\"\\nB"' in prom

    # 6. miyori-bench fails explicitly on unset ${VAR} placeholder in MCP discovery
    bench = _load_script("bin/miyori-bench.py", "_test_miyori_bench_s5")
    fake_root = tmp_path / "bench_root"
    (fake_root / "agent").mkdir(parents=True)
    (fake_root / "agent" / "mcp.json").write_text(
        json.dumps({"servers": {"s1": {"url": "http://127.0.0.1:9100/mcp", "auth": "Bearer ${UNSET_BENCH_TOK_XYZ}"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(bench, "ROOT", fake_root)
    monkeypatch.delenv("UNSET_BENCH_TOK_XYZ", raising=False)
    with pytest.raises(RuntimeError, match="unset"):
        bench._discover_mcp_target("")


def test_r1_registry_gpu_isolation_serialization_and_posix_boot_pid_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import socket
    import threading
    import time

    models_dir = tmp_path / "models"
    models_dir.mkdir()

    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])

    p_cpu = _free_port()
    p_a = _free_port()
    p_b = _free_port()

    stub_script = tmp_path / "srv_stub.py"
    stub_script.write_text(
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "import sys\n"
        "port = int(sys.argv[1])\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_GET(self):\n"
        "        self.send_response(200); self.end_headers(); self.wfile.write(b'{\"status\":\"ok\"}')\n"
        "HTTPServer(('127.0.0.1', port), H).serve_forever()\n",
        encoding="utf-8",
    )

    cat_file = models_dir / "profiles.json"
    cat_file.write_text(
        json.dumps({
            "policy": {"evict": True, "reserve_mib": 0, "boot_timeout": 10, "excluded_gpus": [1]},
            "defaults": {},
            "roles": {},
            "profiles": {
                "cpu-only": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [],
                    "port": p_cpu,
                    "args": [str(stub_script), str(p_cpu)],
                },
                "env-sneak-gpu1": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [0],
                    "port": _free_port(),
                    "env": {"CUDA_VISIBLE_DEVICES": "1"},
                    "args": ["-c", "pass"],
                },
                "gpu0-a": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [0],
                    "port": p_a,
                    "args": [str(stub_script), str(p_a)],
                },
                "gpu0-b": {
                    "backend": "command",
                    "bin": sys.executable,
                    "gpus": [0],
                    "port": p_b,
                    "args": [str(stub_script), str(p_b)],
                },
                "remote-ext": {
                    "backend": "external",
                    "base": "https://api.example.com/v1",
                    "port": p_a,
                    "context": {"default": 0, "max": 0},
                },
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_file)
    monkeypatch.setattr(registry, "STATE", models_dir / "state.json")
    monkeypatch.setattr(registry, "LOCK", models_dir / "state.lock")
    monkeypatch.setattr(registry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(registry, "ROOT", tmp_path)

    # H1: invalid MIYORI_EXCLUDED_GPUS fails closed
    monkeypatch.setenv("MIYORI_EXCLUDED_GPUS", "gpu1")
    with pytest.raises(registry.RegistryError, match="invalid MIYORI_EXCLUDED_GPUS"):
        registry.excluded_gpus()
    monkeypatch.delenv("MIYORI_EXCLUDED_GPUS", raising=False)

    # H1: prof["env"]["CUDA_VISIBLE_DEVICES"]="1" is blocked by launch() and switch_check()
    with pytest.raises(registry.RegistryError, match="GPU 1 is excluded"):
        registry.launch("env-sneak-gpu1", wait=False)
    chk = registry.switch_check()
    assert any("env-sneak-gpu1" in p and "GPU 1" in p for p in chk["problems"])
    # LOW: remote non-loopback external profile ignores port field for loopback collision check
    assert not any(f"port {p_a}" in p for p in chk["problems"])

    # H1: gpus=[] sets CUDA_VISIBLE_DEVICES="" explicitly even if parent env had "0,1"
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,1")
    captured_envs: list[dict[str, str]] = []
    real_popen = registry.subprocess.Popen

    def spy_popen(*args, **kwargs):
        captured_envs.append(dict(kwargs.get("env") or {}))
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(registry.subprocess, "Popen", spy_popen)
    try:
        res_cpu = registry.launch("cpu-only", evict=False, wait=True)
        assert res_cpu["ok"] is True
        assert captured_envs[-1]["CUDA_VISIBLE_DEVICES"] == ""
    finally:
        registry.stop("cpu-only")

    # H2: concurrent launch() of TWO different profiles on GPU 0 serializes via _SWITCH_LOCK
    # so only one profile remains running on GPU 0 (second cleanly evicts first).
    real_sleep = time.sleep
    monkeypatch.setattr(registry.time, "sleep", lambda _s: real_sleep(0.01))
    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[Exception] = []

    def _run_model(mid: str) -> None:
        try:
            barrier.wait(timeout=3.0)
            results.append(registry.launch(mid, evict=True, wait=True))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    ta = threading.Thread(target=_run_model, args=("gpu0-a",))
    tb = threading.Thread(target=_run_model, args=("gpu0-b",))
    ta.start()
    tb.start()
    ta.join(timeout=15.0)
    tb.join(timeout=15.0)
    try:
        assert len(results) >= 1, f"no launch succeeded; errors={errors!r}"
        live = set(registry.running().keys())
        assert len(live & {"gpu0-a", "gpu0-b"}) == 1
    finally:
        registry.stop("gpu0-a")
        registry.stop("gpu0-b")

    # LOW: _alive_posix skips _reap for PIDs owned by active boot wait
    reaped: list[int] = []
    monkeypatch.setattr(registry, "_proc_state", lambda pid: "Z")
    monkeypatch.setattr(registry, "_reap", lambda pid: reaped.append(pid))
    with registry._BOOT_PIDS_LOCK:
        registry._MANAGED_BOOT_PIDS.add(7777)
    try:
        assert registry._alive_posix(7777) is False
        assert reaped == []
    finally:
        with registry._BOOT_PIDS_LOCK:
            registry._MANAGED_BOOT_PIDS.discard(7777)
    assert registry._alive_posix(7777) is False
    assert reaped == [7777]


def test_r1_traceproxy_path_validation_headers_and_per_loop_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient
    from traceproxy import aggregator, trace_proxy

    # H3: strict prefix boundary, encoded traversal, control/query/fragment chars, hop-by-hop headers
    for hdr in ("transfer-encoding", "keep-alive", "proxy-connection", "te", "trailer", "upgrade"):
        assert hdr in trace_proxy._STRIPPED_HEADERS

    for bad in (
        "health_admin",
        "slots_debug",
        "v1/foo%2f..%2fadmin",
        "v1/foo%252f..%252fadmin",
        "v1/models?x=1",
        "v1/models#frag",
        "v1/models\r\n",
        "v1/foo\\bar",
    ):
        with pytest.raises(trace_proxy.HTTPException) as exc:
            trace_proxy._validate_passthrough_path(bad)
        assert exc.value.status_code == 404

    assert trace_proxy._validate_passthrough_path("health") == "health"
    assert trace_proxy._validate_passthrough_path("v1/models") == "v1/models"

    # M4: multiple sequential TestClient lifespans do not leak or raise cross-loop errors
    with TestClient(trace_proxy.app) as c1:
        assert c1.get("/health_admin").status_code == 404
        assert c1.get("/slots_debug").status_code == 404
        assert c1.get("/v1/foo%2f..%2fadmin").status_code == 404
    with TestClient(trace_proxy.app) as c2:
        assert c2.get("/healthz").status_code == 200
    with TestClient(aggregator.app) as a1:
        assert a1.get("/health_admin").status_code == 404
    with TestClient(aggregator.app) as a2:
        assert a2.get("/slots_debug").status_code == 404


def test_r1_onec_chunked_eof_and_locked_offers_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
        mcp_srv = types.ModuleType("mcp.server")
        mcp_fast = types.ModuleType("mcp.server.fastmcp")
        mcp_fast.FastMCP = _DummyFastMCP  # type: ignore[attr-defined]
        mcp_fast.Image = None  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "mcp", mcp_pkg)
        monkeypatch.setitem(sys.modules, "mcp.server", mcp_srv)
        monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", mcp_fast)

    from config.mcp.miyori_mcp import onec_srv

    # M2: truncated chunked stream without 0\r\n and malformed chunk terminator must raise
    with pytest.raises(RuntimeError, match="truncated chunked response"):
        onec_srv.OnecReaderBridge._decode_chunked_http_body(b"5\r\nhello\r\n")
    with pytest.raises(RuntimeError, match="truncated chunked response"):
        onec_srv.OnecReaderBridge._decode_chunked_http_body(b"")
    with pytest.raises(RuntimeError, match="malformed chunk terminator"):
        onec_srv.OnecReaderBridge._decode_chunked_http_body(b"5\r\nhelloXX0\r\n\r\n")

    # H4: onec_offers acquires READER._lock to snapshot _by_product and _rows
    bridge = onec_srv.OnecReaderBridge()
    pid = "11111111-1111-1111-1111-111111111111"
    vid = "22222222-2222-2222-2222-222222222222"
    bridge._index_rows(
        [{"код": "00-1", "товар": "Gloves", "артикул": "A1", "product": pid, "id": vid, "вариант": "M"}],
        source="snapshot",
    )
    lock_acquires = 0
    real_lock = bridge._lock

    class CountingLock:
        def __enter__(self):
            nonlocal lock_acquires
            lock_acquires += 1
            return real_lock.__enter__()

        def __exit__(self, *exc):
            return real_lock.__exit__(*exc)

    bridge._lock = CountingLock()  # type: ignore[assignment]
    monkeypatch.setattr(onec_srv, "READER", bridge)
    monkeypatch.setattr(
        bridge,
        "fetch_live_offers",
        lambda pids: {"as_of": "", "as_of_msk": "", "stocks": {(pid, vid): {"Main": {"free": 3}}}, "prices": {}},
    )
    monkeypatch.setattr(bridge, "ensure_catalog", lambda **kw: None)
    before = lock_acquires
    out = json.loads(onec_srv.onec_offers("00-1"))
    assert out["ok"] is True and out["count"] == 1
    # Must have acquired lock in resolve_product_tokens AND again for onec_offers snapshot
    assert lock_acquires >= before + 2


def test_r1_gateway_shared_last_active_keeps_unidirectional_ws_alive() -> None:
    import asyncio
    from gateway import gateway

    class SlowActiveReader:
        def __init__(self, chunks: list[bytes], delay: float) -> None:
            self._chunks = list(chunks)
            self._delay = delay

        async def read(self, n: int) -> bytes:
            if not self._chunks:
                return b""
            await asyncio.sleep(self._delay)
            return self._chunks.pop(0)

    class SilentReader:
        async def read(self, n: int) -> bytes:
            await asyncio.sleep(5.0)
            return b""

    class SinkWriter:
        def __init__(self) -> None:
            self.buf = bytearray()

        def can_write_eof(self) -> bool:
            return False

        def write(self, data: bytes) -> None:
            self.buf.extend(data)

        async def drain(self) -> None:
            pass

    async def _run() -> tuple[bytes, bool]:
        loop = asyncio.get_running_loop()
        shared = [loop.time()]
        w_active = SinkWriter()
        w_silent = SinkWriter()
        # Active direction sends 4 chunks every 0.05s (total 0.20s) while idle_timeout is 0.12s.
        # Shared last_active must keep the silent direction alive until active side finishes!
        t_active = asyncio.create_task(
            gateway.pump(SlowActiveReader([b"a", b"b", b"c", b"d"], 0.05), w_active, idle_timeout=0.12, last_active=shared)
        )
        t_silent = asyncio.create_task(
            gateway.pump(SilentReader(), w_silent, idle_timeout=0.12, last_active=shared)
        )
        await t_active
        silent_still_alive = not t_silent.done()
        t_silent.cancel()
        await asyncio.gather(t_silent, return_exceptions=True)
        return bytes(w_active.buf), silent_still_alive

    data, still_alive = asyncio.run(_run())
    assert data == b"abcd"
    assert still_alive is True


def test_r1_workers_cuda_visible_devices_mapping_and_studioflow_pixel_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    sf = _load_script("bin/miyori-studioflow-worker.py", "_test_sf_r1")
    assert os.environ.get("CUDA_DEVICE_ORDER") == "PCI_BUS_ID"
    assert sf._MAX_IMAGE_PIXELS == 50_000_000

    class FakeCuda:
        def __init__(self, mem_by_logical: dict[int, int]) -> None:
            self._mem = mem_by_logical

        def is_available(self) -> bool:
            return True

        def device_count(self) -> int:
            return len(self._mem)

        def mem_get_info(self, idx: int) -> tuple[int, int]:
            return self._mem[idx] * 1024 * 1024, 24576 * 1024 * 1024

    class FakeTorch:
        def __init__(self, mem_by_logical: dict[int, int]) -> None:
            self.cuda = FakeCuda(mem_by_logical)

    # StudioFlow: CUDA_VISIBLE_DEVICES=1 must NOT expose physical GPU 1 as cuda:0
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1")
    assert sf._pick_device(FakeTorch({0: 20000}), preferred_gpu="auto", allow_gpu1=False) == "cpu"
    assert sf._pick_device(FakeTorch({0: 20000}), preferred_gpu="0", allow_gpu1=False) == "cpu"
    with pytest.raises(ValueError, match="GPU 1 is excluded"):
        sf._pick_device(FakeTorch({0: 20000}), preferred_gpu="1", allow_gpu1=False)
    assert sf._pick_device(FakeTorch({0: 20000}), preferred_gpu="1", allow_gpu1=True) == "cuda:0"

    # StudioFlow: CUDA_VISIBLE_DEVICES=0,2 maps physical GPU 2 to logical cuda:1
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,2")
    assert sf._pick_device(FakeTorch({0: 4000, 1: 12000}), preferred_gpu="2", allow_gpu1=False) == "cuda:1"
    assert sf._pick_device(FakeTorch({0: 4000, 1: 12000}), preferred_gpu="auto", allow_gpu1=False) == "cuda:1"

    if importlib.util.find_spec("numpy") is not None and importlib.util.find_spec("PIL") is not None:
        bg = _load_script("bin/miyori-bg-worker.py", "_test_bg_r1")
        monkeypatch.delenv("MIYORI_BG_ALLOW_GPU1", raising=False)
        monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1")
        assert bg._BgEngine._pick_device(FakeTorch({0: 20000}), 2500) == "cpu"
        monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,2")
        assert bg._BgEngine._pick_device(FakeTorch({0: 4000, 1: 12000}), 2500) == "cuda:1"


def test_r1_tools_grep_safety_device_argv_hub_window_telemetry_and_bench(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from agent import observability, telemetry, tools as agent_tools
    from hub import app as hub_app

    # M5: _python_grep_fallback skips symlink escapes, >8 MiB files, and binary files
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET_NEEDLE\n", encoding="utf-8")
    (ws / "good.txt").write_text("hello SECRET_NEEDLE\n", encoding="utf-8")
    (ws / "bin.dat").write_bytes(b"\x00\x01SECRET_NEEDLE\n")
    big = ws / "big.txt"
    big.write_text("x" * 2048 + "\nSECRET_NEEDLE\n", encoding="utf-8")

    sym_ok = True
    try:
        (ws / "escape.txt").symlink_to(outside)
    except OSError:
        sym_ok = False

    monkeypatch.setattr(agent_tools, "_allowed_local_roots", lambda: [ws.resolve()])
    monkeypatch.setattr(agent_tools, "_MAX_GREP_FILE_BYTES", 1024)
    hits = agent_tools._python_grep_fallback("SECRET_NEEDLE", ws, "*", 50)
    assert len(hits) == 1
    assert "good.txt" in hits[0]
    if sym_ok:
        assert not any("escape.txt" in h for h in hits)

    # M7: miyori-device Windows CommandLineToArgvW parser
    dev = _load_script("bin/miyori-device.py", "_test_miyori_device_r1")
    assert dev._split_command_argv('tool --flag="hello world" C:\\Path\\file.txt', is_windows=True) == [
        "tool",
        "--flag=hello world",
        "C:\\Path\\file.txt",
    ]
    assert dev._split_command_argv('tool "say \\"hi\\"" a"b c"d', is_windows=True) == [
        "tool",
        'say "hi"',
        "ab cd",
    ]
    with pytest.raises(ValueError, match="unterminated"):
        dev._split_command_argv('tool "unclosed', is_windows=True)

    # M6: observability registers atexit non-blocking shutdown on pool creation
    reg_calls: list[tuple] = []
    monkeypatch.setattr(observability, "_EXPORT_POOL", None)
    monkeypatch.setattr(observability.atexit, "register", lambda *a, **kw: reg_calls.append((a, kw)))
    ok_sub = observability._submit_export(lambda: None)
    assert ok_sub is True
    assert len(reg_calls) == 1 and reg_calls[0][1].get("wait") is False
    if observability._EXPORT_POOL is not None:
        observability._EXPORT_POOL.shutdown(wait=True)
        observability._EXPORT_POOL = None

    # LOW: hub test_runs uses window function so 205 runs of one test do not hide older distinct tests
    db_path = tmp_path / "bench_r1.sqlite"
    monkeypatch.setattr(hub_app, "DB", db_path)
    monkeypatch.setattr(hub_app, "_INITIALIZED_DBS", set())
    hub_app.store_tests("m-win", [{"id": "old_unique", "ok": True, "wall_s": 0.2}])
    hub_app.store_tests("m-win", [{"id": "spam_test", "ok": True, "wall_s": 0.1}] * 205)
    runs = hub_app.test_runs("m-win", limit=200)
    assert "old_unique" in runs and "spam_test" in runs

    # LOW: telemetry _escape_prom_label preserves 0
    assert telemetry._escape_prom_label(0) == "0"
    assert telemetry._escape_prom_label(None) == ""

    # LOW: miyori-bench expands ${VAR} in spec["env"] & spec["url"], and CLI extra_auth overrides unset auth
    bench = _load_script("bin/miyori-bench.py", "_test_miyori_bench_r1")
    broot = tmp_path / "broot"
    (broot / "agent").mkdir(parents=True)
    (broot / "agent" / "mcp.json").write_text(
        json.dumps({
            "servers": {
                "s1": {
                    "url": "http://127.0.0.1:${MCP_PORT_R1}/mcp",
                    "env": {"MCP_PORT_R1": "${REAL_PORT_R1}"},
                    "auth": "Bearer ${UNSET_AUTH_R1}",
                }
            }
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(bench, "ROOT", broot)
    monkeypatch.setenv("REAL_PORT_R1", "9199")
    monkeypatch.delenv("UNSET_AUTH_R1", raising=False)
    url, hdrs = bench._discover_mcp_target("", extra_auth="Bearer cli-override")
    assert url == "http://127.0.0.1:9199/mcp"
    assert hdrs["Authorization"] == "Bearer cli-override"
