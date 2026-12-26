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
