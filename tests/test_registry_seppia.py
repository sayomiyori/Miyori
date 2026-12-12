"""seppia backend: the engine of record for qwen4-35b-a3b on this rig.

The launch line is copied from the lab's measured 512K profile
(`qwen4-35b-a3b-lab`, docs/seppia-512k-tuning.md):

    CUDA_VISIBLE_DEVICES=0 ./bin/seppia serve
      --drafter dflash2 --drafter-path /srv/models/weights/coding/dflash2-radix
      --quant kv=seal2 --embed-host --ctx 524288 --host 0.0.0.0 --port 8003

These tests pin the command shape, not the engine: nothing here starts a process.
"""
from __future__ import annotations

import json

import pytest

from models import registry


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    """A catalog with one seppia profile and a real-looking binary in tmp."""
    binary = tmp_path / "bin" / "seppia"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    weights = tmp_path / "weights" / "seppia"
    weights.mkdir(parents=True)
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    data = {
        "policy": {"evict": True, "reserve_mib": 0, "boot_timeout": 5},
        "defaults": {"backend": "seppia"},
        "roles": {"agent": "qwen4-35b-a3b"},
        "profiles": {
            "qwen4-35b-a3b": {
                "gpus": [0],
                "port": 8003,
                "cwd": str(weights),
                "drafter": "dflash2",
                "drafter_path": str(tmp_path / "weights" / "dflash2-radix"),
                "kv_quant": "seal2",
                "embed_host": True,
                "n_ctx": 524288,
                "context": {"default": 524288, "max": 524288},
            },
        },
    }
    (models_dir / "profiles.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(registry, "CATALOG", models_dir / "profiles.json")
    monkeypatch.setattr(registry, "STATE", models_dir / "state.json")
    monkeypatch.setattr(registry, "LOCK", models_dir / "state.lock")
    monkeypatch.setattr(registry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(registry, "ROOT", tmp_path)
    monkeypatch.setattr(registry, "SEPPIA", str(binary))
    return data


def test_seppia_command_matches_the_lab_launch_line(rig):
    prof = registry._merged(registry.catalog(), "qwen4-35b-a3b")
    cmd = registry._cmd(prof)
    assert cmd[1:] == [
        "serve",
        "--drafter", "dflash2",
        "--drafter-path", str(registry.ROOT / "weights" / "dflash2-radix"),
        "--quant", "kv=seal2",
        "--embed-host",
        "--ctx", "524288",
        "--host", "127.0.0.1",
        "--port", "8003",
    ]


def test_seppia_profile_is_startable(rig):
    card = next(c for c in registry.status()["models"] if c["id"] == "qwen4-35b-a3b")
    assert card["startable"] is True
    assert card["backend"] == "seppia"
    assert card["bin"].endswith("seppia")


def test_weights_directory_is_checked_instead_of_a_model_file(rig):
    report = registry.switch_check()
    assert report["ok"], report["problems"]


def test_missing_weights_directory_is_a_problem(rig, tmp_path):
    data = json.loads((registry.CATALOG).read_text(encoding="utf-8"))
    data["profiles"]["qwen4-35b-a3b"]["cwd"] = str(tmp_path / "gone")
    registry.CATALOG.write_text(json.dumps(data), encoding="utf-8")
    report = registry.switch_check()
    assert not report["ok"]
    assert any("weights directory missing" in p for p in report["problems"])


def test_missing_binary_is_named(rig, monkeypatch):
    monkeypatch.setattr(registry, "SEPPIA", str(registry.ROOT / "no-such-seppia"))
    prof = registry._merged(registry.catalog(), "qwen4-35b-a3b")
    with pytest.raises(registry.RegistryError) as exc:
        registry._cmd(prof)
    assert "MIYORI_SEPPIA_BIN" in str(exc.value)


def test_seppia_emits_mmproj_and_vision_quant_when_projector_exists(rig, tmp_path):
    mmproj = tmp_path / "weights" / "mmproj-BF16.gguf"
    mmproj.write_bytes(b"gguf")
    data = json.loads(registry.CATALOG.read_text(encoding="utf-8"))
    data["profiles"]["qwen4-35b-a3b"]["mmproj"] = str(mmproj)
    data["profiles"]["qwen4-35b-a3b"]["vision_quant"] = "int8"
    data["profiles"]["qwen4-35b-a3b"]["no_kv_grow"] = True
    registry.CATALOG.write_text(json.dumps(data), encoding="utf-8")

    prof = registry._merged(registry.catalog(), "qwen4-35b-a3b")
    cmd = registry._cmd(prof)
    assert "--vision" in cmd
    assert "--mmproj" not in cmd
    assert cmd[cmd.index("--vision") + 1] == str(mmproj)
    assert cmd[cmd.index("--quant") + 1] == "kv=seal2,vision=int8"
    assert "--no-kv-grow" in cmd


def test_seppia_positional_model_and_model_id(rig, tmp_path):
    gguf = tmp_path / "weights" / "Qwen4-35B-A3B.gguf"
    gguf.write_bytes(b"gguf")
    data = json.loads(registry.CATALOG.read_text(encoding="utf-8"))
    data["profiles"]["qwen4-35b-a3b"]["model_path"] = str(gguf)
    data["profiles"]["qwen4-35b-a3b"]["alias"] = "qwen4-35b-a3b"
    registry.CATALOG.write_text(json.dumps(data), encoding="utf-8")

    prof = registry._merged(registry.catalog(), "qwen4-35b-a3b")
    cmd = registry._cmd(prof)
    assert cmd[1] == "serve"
    assert cmd[2] == str(gguf)
    assert "--model" not in cmd
    assert "--model-id" in cmd
    assert cmd[cmd.index("--model-id") + 1] == "qwen4-35b-a3b"

    report = registry.switch_check()
    assert report["ok"] is True


def test_seppia_missing_mmproj_omits_flag_and_warns_in_switch_check(rig, tmp_path):
    missing = tmp_path / "weights" / "missing-mmproj.gguf"
    data = json.loads(registry.CATALOG.read_text(encoding="utf-8"))
    data["profiles"]["qwen4-35b-a3b"]["mmproj"] = str(missing)
    data["profiles"]["qwen4-35b-a3b"]["vision_quant"] = "int8"
    registry.CATALOG.write_text(json.dumps(data), encoding="utf-8")

    prof = registry._merged(registry.catalog(), "qwen4-35b-a3b")
    cmd = registry._cmd(prof)
    assert "--vision" not in cmd
    assert "--mmproj" not in cmd
    assert cmd[cmd.index("--quant") + 1] == "kv=seal2"

    report = registry.switch_check()
    assert report["ok"] is True
    assert any("mmproj missing" in note for note in report["notes"])


def test_external_profile_honors_health_path_and_zero_context(rig, monkeypatch):
    data = json.loads(registry.CATALOG.read_text(encoding="utf-8"))
    data["profiles"]["comfyui"] = {
        "backend": "external",
        "base": "http://127.0.0.1:8188",
        "gpus": [2],
        "port": 8188,
        "health_path": "/system_stats",
        "context": {"default": 0, "max": 0},
    }
    registry.CATALOG.write_text(json.dumps(data), encoding="utf-8")

    seen: list[str] = []
    monkeypatch.setattr(registry, "_http_ok", lambda url, tok="": seen.append(url) or True)
    assert registry.online("comfyui") is True
    assert seen == ["http://127.0.0.1:8188/system_stats"]

    assert registry.context_limits("comfyui") == {"default": 0, "max": 0}
    with pytest.raises(registry.RegistryError) as exc:
        registry.assert_fits("comfyui", 10, 64)
    assert "context_exceeds_model_limit" in str(exc.value)


def test_rig_profiles_exclude_gpu1_and_enable_gpu0_native_vision():
    from pathlib import Path

    cfg_path = Path(__file__).resolve().parents[1] / "config" / "miyori" / "profiles.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    profs = cfg["profiles"]

    for mid, prof in profs.items():
        assert 1 not in (prof.get("gpus") or []), f"{mid} must never touch GPU 1"
    assert "qwen-vl-27b" not in profs

    brain = profs["qwen4-35b-a3b"]
    assert brain["gpus"] == [0]
    assert brain["mmproj"].endswith("mmproj-BF16.gguf")
    assert brain["vision_quant"] == "int8"
    assert profs["comfyui"]["gpus"] == [2]
    assert cfg["roles"]["media"] == "qwen4-35b-a3b"
