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
