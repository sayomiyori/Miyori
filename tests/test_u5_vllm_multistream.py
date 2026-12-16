"""U-5 tests: vLLM multi-stream command builder, post-eviction VRAM drain, and GPU 0 profile."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from models import registry

HERE = Path(__file__).resolve().parent.parent


def test_vllm_binary_and_cmd_builder(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(registry, "token_for", lambda _mid: "")
    vllm_bin = tmp_path / "vllm"
    vllm_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    weights = tmp_path / "Qwen3.5-9B-W4A16"
    weights.mkdir()
    tmpl = weights / "chat_template.jinja"
    tmpl.write_text("{{ messages }}", encoding="utf-8")

    prof = {
        "id": "qwen3.5-9b-vllm",
        "backend": "vllm",
        "port": 8043,
        "bin": str(vllm_bin),
        "model_path": str(weights),
        "alias": "qwen3.5-9b-vllm",
        "chat_template": str(tmpl),
        "n_ctx": 262144,
        "gpu_util": 0.90,
        "max_num_seqs": 16,
        "args": ["--language-model-only", "--enable-prefix-caching"],
    }
    b_path, b_env, b_name = registry._binary_for(prof)
    assert b_path == str(vllm_bin)
    assert b_env == "MIYORI_VLLM_BIN"
    assert b_name == "vllm"

    cmd = registry._cmd_vllm(prof)
    assert cmd[:3] == [str(vllm_bin), "serve", str(weights)]
    assert "--served-model-name" in cmd and "qwen3.5-9b-vllm" in cmd
    assert "--chat-template" in cmd and str(tmpl) in cmd
    assert "--max-model-len" in cmd and "262144" in cmd
    assert "--gpu-memory-utilization" in cmd and "0.9" in cmd
    assert "--max-num-seqs" in cmd and "16" in cmd
    assert "--language-model-only" in cmd and "--enable-prefix-caching" in cmd


def test_launch_waits_for_vram_drain_after_eviction_and_sets_env(monkeypatch, tmp_path: Path) -> None:
    bin_vllm = tmp_path / "vllm"
    bin_vllm.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    weights_vllm = tmp_path / "w-vllm"
    weights_vllm.mkdir()
    weights_sep = tmp_path / "w-sep.gguf"
    weights_sep.write_bytes(b"GGUF")

    cat_path = tmp_path / "profiles.json"
    cat_path.write_text(
        json.dumps({
            "policy": {"evict": True, "reserve_mib": 1024, "boot_timeout": 5},
            "roles": {"agent": "qwen4-35b-a3b"},
            "profiles": {
                "qwen4-35b-a3b": {
                    "label": "Seppia",
                    "backend": "seppia",
                    "gpus": [0],
                    "port": 8003,
                    "model_path": str(weights_sep),
                    "vram_mib": 21100,
                    "systemd_unit": "hardpro-seppia-brain.service",
                },
                "qwen3.5-9b-vllm": {
                    "label": "vLLM",
                    "backend": "vllm",
                    "gpus": [0],
                    "port": 8043,
                    "bin": str(bin_vllm),
                    "cwd": str(tmp_path),
                    "model_path": str(weights_vllm),
                    "vram_mib": 21500,
                    "env": {"VLLM_WORKER_MULTIPROC_METHOD": "spawn"},
                },
            },
        }),
        encoding="utf-8",
    )

    monkeypatch.setattr(registry, "CATALOG", cat_path)
    monkeypatch.setattr(registry, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")
    monkeypatch.setattr(registry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(registry, "online", lambda mid: mid == "qwen4-35b-a3b")
    monkeypatch.setattr(registry, "stop", lambda mid: {"ok": True, "model": mid, "stopped": True})
    monkeypatch.setattr(registry.time, "sleep", lambda _s: None)

    vram_checks = iter([
        {"ok": False, "error": "GPU 0 busy"},
        {"ok": False, "error": "GPU 0 draining"},
        {"ok": True, "error": ""},
    ])
    monkeypatch.setattr(registry, "_vram_check", lambda _p: next(vram_checks))

    seen_env: dict[str, str] = {}

    class DummyProc:
        pid = 42424
        returncode = None

        def poll(self):
            return None

    def fake_popen(_cmd, **kwargs):
        seen_env.update(kwargs.get("env") or {})
        return DummyProc()

    monkeypatch.setattr(registry.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(registry, "_identity", lambda _pid: "12345")
    monkeypatch.setattr(registry, "_health", lambda port, timeout=0.6: int(port) == 8043)

    res = registry.launch("qwen3.5-9b-vllm")
    assert res["ok"] is True
    assert res["evicted"] == ["qwen4-35b-a3b"]
    assert seen_env.get("CUDA_VISIBLE_DEVICES") == "0"
    assert seen_env.get("VLLM_WORKER_MULTIPROC_METHOD") == "spawn"


def test_rig_catalog_u5_vllm_profile_and_seppia_systemd_unit(monkeypatch) -> None:
    cfg_path = HERE / "config" / "miyori" / "profiles.json"
    monkeypatch.setattr(registry, "CATALOG", cfg_path)

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    profs = cfg["profiles"]

    assert profs["qwen4-35b-a3b"]["systemd_unit"] == "hardpro-seppia-brain.service"

    vllm_prof = profs["qwen3.5-9b-vllm"]
    assert vllm_prof["backend"] == "vllm"
    assert vllm_prof["gpus"] == [0]
    assert 1 not in vllm_prof["gpus"]
    assert vllm_prof["autostart"] is False

    limits = registry.context_limits("qwen3.5-9b-vllm")
    assert limits["default"] == limits["max"]
    assert limits["max"] == int(vllm_prof["n_ctx"])

    with pytest.raises(registry.RegistryError, match="context_exceeds_model_limit"):
        registry.assert_fits("qwen3.5-9b-vllm", limits["max"] + 1000, 128)
