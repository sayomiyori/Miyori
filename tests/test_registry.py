import json
from unittest.mock import Mock

import pytest

from models import registry


@pytest.fixture()
def catalog(tmp_path, monkeypatch):
    """Point the registry at a throwaway catalog and state file."""
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    data = {
        "policy": {"evict": True, "reserve_mib": 0, "boot_timeout": 5},
        "defaults": {"backend": "llamacpp"},
        "roles": {"agent": "plain"},
        "profiles": {
            "plain": {"gpus": [0], "port": 9001, "model_path": str(tmp_path / "missing.gguf")},
            "long": {"gpus": [3], "port": 9002, "model_path": str(tmp_path / "missing.gguf"),
                     "context": {"default": 524288, "max": 1048576}},
            "bad": {"gpus": [2], "port": 9003, "model_path": str(tmp_path / "missing.gguf"),
                    "context": {"default": 1048576, "max": 524288}},
            "remote": {"backend": "external", "base": "https://api.example.com/",
                       "token_env": "TEST_TOKEN",
                       "context": {"default": 131072, "max": 200000}},
        },
    }
    (models_dir / "profiles.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(registry, "CATALOG", models_dir / "profiles.json")
    monkeypatch.setattr(registry, "STATE", models_dir / "state.json")
    monkeypatch.setattr(registry, "LOCK", models_dir / "state.lock")
    monkeypatch.setattr(registry, "SWITCH_LOCK_FILE", models_dir / "switch.lock")
    monkeypatch.setattr(registry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(registry, "ROOT", tmp_path)
    return data


def test_platform_context_default(catalog):
    limits = registry.context_limits("plain")
    assert limits == {"default": 524288, "max": 524288}


def test_profile_override_keeps_platform_default(catalog):
    limits = registry.context_limits("long")
    assert limits["max"] == 1048576
    assert limits["default"] == 524288


def test_default_above_max_is_a_catalog_error(catalog):
    with pytest.raises(registry.RegistryError):
        registry.context_limits("bad")


def test_assert_fits_returns_requested_budget(catalog):
    assert registry.assert_fits("plain", 1000, 4000) == 4000


def test_assert_fits_clamps_to_remaining_room(catalog):
    allowed = registry.assert_fits("plain", 524000, 4000)
    assert allowed == 288


def test_assert_fits_rejects_prompt_over_limit(catalog):
    with pytest.raises(registry.RegistryError) as exc:
        registry.assert_fits("plain", 600000, 128)
    assert "context_exceeds_model_limit" in str(exc.value)


def test_assert_fits_rejects_when_no_room_for_answer(catalog):
    with pytest.raises(registry.RegistryError):
        registry.assert_fits("plain", 524280, 128)


def test_external_backend_uses_declared_base(catalog, monkeypatch):
    monkeypatch.setenv("TEST_TOKEN", "secret")
    assert registry.base_for("remote") == "https://api.example.com"
    assert registry.token_for("remote") == "secret"


def test_local_backend_uses_loopback_port(catalog):
    assert registry.base_for("plain") == "http://127.0.0.1:9001"


def test_role_roundtrip(catalog):
    assert registry.model_for_role("agent") == "plain"
    registry.set_role("agent", "long")
    assert registry.model_for_role("agent") == "long"


@pytest.mark.parametrize("ready", [True, False])
def test_switch_external_uses_one_probe_and_only_binds_when_ready(catalog, monkeypatch, ready):
    probe = Mock(side_effect=[ready, not ready])
    monkeypatch.setattr(registry, "_http_ok", probe)
    result = registry.switch("agent", "remote")
    assert registry.model_for_role("agent") == ("remote" if ready else "plain")
    assert result["ok"] is ready
    assert bool(result["error"]) is not ready
    probe.assert_called_once()


def test_switch_validates_role_before_launch_and_supports_offline_binding(catalog, monkeypatch):
    launch = Mock(return_value={"ok": True})
    monkeypatch.setattr(registry, "launch", launch)
    with pytest.raises(registry.RegistryError, match="role name"):
        registry.switch("bad role", "remote")
    assert registry.model_for_role("agent") == "plain"
    assert registry.switch("agent", "remote", start=False)["ok"]
    assert registry.model_for_role("agent") == "remote"
    launch.assert_not_called()


def test_drop_profile_refuses_bound_role(catalog):
    with pytest.raises(registry.RegistryError):
        registry.drop_profile("plain")


def test_upsert_profile_validates_name(catalog):
    with pytest.raises(registry.RegistryError):
        registry.upsert_profile("bad name!", {})
    registry.upsert_profile("extra", {"port": 9010, "gpus": []})
    assert "extra" in registry.profiles()


def test_switch_check_reports_problems(catalog):
    report = registry.switch_check()
    assert report["ok"] is False
    joined = " ".join(report["problems"])
    assert "model missing" in joined
    assert "role agent points at unknown model" not in joined


def test_switch_check_flags_duplicate_port_and_bad_context(catalog):
    registry.upsert_profile("dup", {"port": 9001, "gpus": [0],
                                    "model_path": str(catalog and __file__)})
    report = registry.switch_check()
    joined = " ".join(report["problems"])
    assert "port 9001" in joined
    assert "context" in joined


def test_status_exposes_context_per_model(catalog):
    status = registry.status()
    by_id = {card["id"]: card for card in status["models"]}
    assert by_id["plain"]["context"]["max"] == 524288
    assert by_id["long"]["context"]["max"] == 1048576
    assert by_id["bad"]["context_error"]
    assert status["platform_context"] == 524288
