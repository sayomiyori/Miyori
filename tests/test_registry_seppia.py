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
