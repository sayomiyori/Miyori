"""Tests for model subgroup metadata, uncensored profiles, and systemd_unit GPU eviction."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from agent import providers
from models import registry


def test_registry_and_provider_subgroup_metadata(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(registry, "CATALOG", Path("models/profiles.json").resolve())
    monkeypatch.setattr(registry, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")
    monkeypatch.setattr(registry, "gpus", lambda: [])
    monkeypatch.setattr(registry, "online", lambda _mid: False)

    st = registry.status()
    by_id = {m["id"]: m for m in st["models"]}
    assert by_id["qwen4-35b-a3b"]["group"] == "stock"
    assert by_id["qwen4-35b-a3b"]["badge"] == "512K · Сток"
    assert by_id["qwen4-35b-a3b-sc117"]["group"] == "uncensored"
    assert by_id["qwen4-35b-a3b-sc117"]["recommended"] is True
    assert "647" in by_id["qwen4-35b-a3b-sc117"]["badge"]
    assert by_id["qwen4-35b-a3b-unbound"]["group"] == "uncensored"

    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    providers.upsert_provider({
        "id": "mock-go",
        "kind": "custom",
        "label": "Mock Go",
        "base": "https://api.example.com/v1",
        "api_key": "sk-test-1234",
        "models": ["deepseek-v4.1-flash"],
    })
    cards = providers.as_model_cards()
    assert len(cards) == 1
    assert cards[0]["group"] == "api:mock-go"
    assert cards[0]["group_label"] == "Mock Go"


def test_systemd_unit_eviction_and_relaunch(monkeypatch, tmp_path: Path) -> None:
    bin_file = tmp_path / "seppia"
    bin_file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    w_stock = tmp_path / "stock.gguf"
    w_uncens = tmp_path / "sc117.gguf"
    w_stock.write_bytes(b"GGUF")
    w_uncens.write_bytes(b"GGUF")

    cat_path = tmp_path / "profiles.json"
    cat_path.write_text(
        json.dumps({
            "policy": {"evict": True, "reserve_mib": 1024, "boot_timeout": 5},
            "roles": {"agent": "qwen4-35b-a3b"},
            "profiles": {
                "qwen4-35b-a3b": {
                    "label": "Stock",
                    "backend": "seppia",
                    "gpus": [0],
                    "port": 8003,
                    "bin": str(bin_file),
                    "cwd": str(tmp_path),
                    "model_path": str(w_stock),
                    "vram_mib": 21100,
                    "systemd_unit": "test-seppia-brain.service",
                },
                "qwen4-35b-a3b-sc117": {
                    "label": "SC117",
                    "backend": "seppia",
                    "gpus": [0],
                    "port": 8023,
                    "bin": str(bin_file),
                    "cwd": str(tmp_path),
                    "model_path": str(w_uncens),
                    "vram_mib": 21100,
                    "systemd_unit": "test-seppia-sc117.service",
                },
            },
        }),
        encoding="utf-8",
    )

    monkeypatch.setattr(registry, "CATALOG", cat_path)
    monkeypatch.setattr(registry, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")
    monkeypatch.setattr(registry, "gpus", lambda: [{"index": 0, "name": "RTX 3090", "used_mib": 100, "total_mib": 24576}])

    active_ports = {8003}
    sys_cmds: list[list[str]] = []

    monkeypatch.setattr(
        registry,
        "_systemd_cmd",
        lambda prof, action: ["systemctl", "--user", action, prof["systemd_unit"]] if prof.get("systemd_unit") else None,
    )
    monkeypatch.setattr(registry, "_health", lambda port, timeout=0.6: int(port) in active_ports)

    def fake_run(cmd, **kwargs):
        sys_cmds.append(list(cmd))
        if cmd[2] == "stop" and cmd[3] == "test-seppia-brain.service":
            active_ports.discard(8003)
        elif cmd[2] == "start" and cmd[3] == "test-seppia-sc117.service":
            active_ports.add(8023)
        elif cmd[2] == "stop" and cmd[3] == "test-seppia-sc117.service":
            active_ports.discard(8023)
        elif cmd[2] == "start" and cmd[3] == "test-seppia-brain.service":
            active_ports.add(8003)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(registry.subprocess, "run", fake_run)
    monkeypatch.setattr(registry.time, "sleep", lambda _s: None)

    res1 = registry.launch("qwen4-35b-a3b-sc117")
    assert res1["ok"] is True
    assert res1["evicted"] == ["qwen4-35b-a3b"]
    assert ["systemctl", "--user", "stop", "test-seppia-brain.service"] in sys_cmds
    assert ["systemctl", "--user", "start", "test-seppia-sc117.service"] in sys_cmds

    res2 = registry.launch("qwen4-35b-a3b")
    assert res2["ok"] is True
    assert res2["evicted"] == ["qwen4-35b-a3b-sc117"]
