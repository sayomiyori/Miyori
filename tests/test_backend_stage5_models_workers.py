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

    # launch refuses GPU 1 even if hand-edited in profiles.json
    with pytest.raises(registry.RegistryError, match="GPU 1 is excluded"):
        registry.launch("rogue-gpu1", wait=False)

    # switch_check flags GPU 1 violation
    chk = registry.switch_check()
    assert chk["ok"] is False
    assert any("rogue-gpu1" in p and "GPU 1" in p for p in chk["problems"])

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
    with pytest.raises(ValueError, match="pixel safety limit|Invalid raster image"):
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
    monkeypatch.setenv("MIYORI_BG_REVISION", "rev-pinned-test")
    sf = _load_script("bin/miyori-studioflow-worker.py", "_test_studioflow_s5")
    eng = sf._StudioFlowEngine(preferred_gpu="cpu")
    assert eng.birefnet_revision == "rev-pinned-test"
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
        with pytest.raises(ValueError, match="pixel safety limit|Invalid raster image"):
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
    assert gateway.IDLE_TIMEOUT == 300.0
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
