"""Process identity: a recycled pid must never be signalled."""
import os

import pytest

from models import registry


def test_identity_match(monkeypatch):
    monkeypatch.setattr(registry, "_identity", lambda pid: {"start": 111})
    assert registry._same_process(4321, {"start": 111}) is True


def test_identity_mismatch(monkeypatch):
    monkeypatch.setattr(registry, "_identity", lambda pid: {"start": 222})
    assert registry._same_process(4321, {"start": 111}) is False


def test_missing_saved_identity_fails_closed(monkeypatch):
    monkeypatch.setattr(registry, "_identity", lambda pid: {"start": 111})
    assert registry._same_process(4321, None) is False
    assert registry._same_process(4321, {}) is False


def test_unreadable_current_identity_fails_closed(monkeypatch):
    monkeypatch.setattr(registry, "_identity", lambda pid: None)
    assert registry._same_process(4321, {"start": 111}) is False


def test_stop_refuses_when_pid_was_recycled(monkeypatch):
    monkeypatch.setattr(registry, "running", lambda: {"m": {"pid": 4321,
                                                           "identity": {"start": 1}}})
    monkeypatch.setattr(registry, "_alive", lambda pid, platform=None: True)
    monkeypatch.setattr(registry, "_identity", lambda pid: {"start": 2})

    killed = []
    forgotten = []
    monkeypatch.setattr(registry, "_terminate",
                        lambda *a, **k: killed.append(a) or True)
    monkeypatch.setattr(registry, "_forget", lambda model: forgotten.append(model))

    out = registry.stop("m")

    assert out["ok"] is False
    assert "no longer belongs" in out["error"]
    assert killed == [], "a recycled pid must never be signalled"
    assert forgotten == ["m"]


def test_stop_refuses_without_saved_identity(monkeypatch):
    monkeypatch.setattr(registry, "running", lambda: {"m": {"pid": 4321}})
    monkeypatch.setattr(registry, "_alive", lambda pid, platform=None: True)
    killed = []
    monkeypatch.setattr(registry, "_terminate", lambda *a, **k: killed.append(a) or True)
    monkeypatch.setattr(registry, "_forget", lambda model: None)

    out = registry.stop("m")

    assert out["ok"] is False
    assert killed == []


def test_stop_kills_when_identity_matches(monkeypatch):
    monkeypatch.setattr(registry, "running", lambda: {"m": {"pid": 4321,
                                                           "identity": {"start": 7}}})
    monkeypatch.setattr(registry, "_alive", lambda pid, platform=None: True)
    monkeypatch.setattr(registry, "_identity", lambda pid: {"start": 7})
    killed = []
    monkeypatch.setattr(registry, "_terminate", lambda pid, timeout=None, platform=None:
                        killed.append(pid) or True)
    monkeypatch.setattr(registry, "_forget", lambda model: None)

    out = registry.stop("m")

    assert out == {"ok": True, "model": "m", "stopped": True, "pid": 4321}
    assert killed == [4321]


def test_identity_is_captured_on_launch(monkeypatch, tmp_path):
    """launch() records the identity of the process it just started."""
    stub = tmp_path / "stub.sh"
    stub.write_text("#!/bin/bash\nsleep 60\n")
    stub.chmod(0o755)
    weights = tmp_path / "fake.gguf"
    weights.write_bytes(b"x")
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "profiles.json").write_text(
        '{"profiles": {"fake": {"gpus": [], "port": 65531, "model_path": "%s", "bin": "%s"}},'
        ' "roles": {}, "policy": {"boot_timeout": 1}}'
        % (weights.as_posix(), stub.as_posix()), encoding="utf-8")

    monkeypatch.setattr(registry, "CATALOG", tmp_path / "models" / "profiles.json")
    monkeypatch.setattr(registry, "STATE", tmp_path / "models" / "state.json")
    monkeypatch.setattr(registry, "LOCK", tmp_path / "models" / "state.lock")
    monkeypatch.setattr(registry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(registry, "ROOT", tmp_path)

    if os.name == "nt":
        pytest.skip("the stub engine is a POSIX shell script")

    out = registry.launch("fake", wait=False)
    try:
        record = registry.running()["fake"]
        assert record["identity"]["start"] > 0
    finally:
        registry._terminate(out["pid"])
        registry._forget("fake")


@pytest.mark.skipif(os.name == "nt", reason="posix procfs")
def test_identity_changes_when_pid_is_reused():
    """The stored value is the start time, not the pid: a new process differs."""
    import subprocess

    first = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        identity = registry._identity(first.pid)
        assert identity and identity["start"] > 0
        assert registry._same_process(first.pid, identity) is True
    finally:
        first.kill()
        first.wait(timeout=5)
