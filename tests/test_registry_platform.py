"""Platform behaviour of the model registry: liveness and termination.

The regression these tests exist for: on Windows ``os.kill(pid, 0)`` is not a
probe, it is ``TerminateProcess``. The old ``_alive()`` therefore killed the
process it was asked about, and ``stop()`` used ``os.killpg`` which does not
exist on Windows at all.
"""
import os

import pytest

from models import registry


def test_alive_dispatches_by_platform(monkeypatch):
    calls = []
    monkeypatch.setattr(registry, "_alive_windows",
                        lambda pid: calls.append(("nt", pid)) or True)
    monkeypatch.setattr(registry, "_alive_posix",
                        lambda pid: calls.append(("posix", pid)) or False)

    assert registry._alive(123, platform="nt") is True
    assert registry._alive(123, platform="posix") is False
    assert calls == [("nt", 123), ("posix", 123)]


def test_alive_never_sends_signal_zero_on_windows(monkeypatch):
    """Regression for H1: probing with signal 0 must be impossible on Windows."""
    def boom(pid, sig):
        raise AssertionError("signal 0 must not be sent to a Windows pid")

    monkeypatch.setattr(os, "kill", boom)
    monkeypatch.setattr(registry, "_alive_windows", lambda pid: True)
    assert registry._alive(os.getpid(), platform="nt") is True


def test_alive_posix_probes_with_signal_zero(monkeypatch):
    monkeypatch.setattr(registry, "_proc_state", lambda pid: "S")
    seen = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: seen.append((pid, sig)))
    assert registry._alive(4242, platform="posix") is True
    assert seen == [(4242, 0)]


def test_alive_posix_missing_process(monkeypatch):
    monkeypatch.setattr(registry, "_proc_state", lambda pid: "S")

    def gone(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(os, "kill", gone)
    assert registry._alive(4242, platform="posix") is False


def test_alive_posix_permission_error_means_running(monkeypatch):
    monkeypatch.setattr(registry, "_proc_state", lambda pid: "S")

    def foreign(pid, sig):
        raise PermissionError

    monkeypatch.setattr(os, "kill", foreign)
    assert registry._alive(4242, platform="posix") is True


def test_alive_zero_pid_is_false():
    assert registry._alive(0) is False
    assert registry._alive(0, platform="nt") is False


def test_spawn_kwargs_posix_uses_new_session():
    assert registry._spawn_kwargs(platform="posix") == {"start_new_session": True}


def test_spawn_kwargs_windows_uses_process_group():
    kwargs = registry._spawn_kwargs(platform="nt")
    flag = getattr(registry.subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if flag:
        assert kwargs["creationflags"] & flag
    else:
        assert kwargs == {}


def test_terminate_dispatches_by_platform(monkeypatch):
    seen = []
    monkeypatch.setattr(registry, "_terminate_windows",
                        lambda pid, timeout: seen.append(("nt", pid)) or True)
    monkeypatch.setattr(registry, "_terminate_posix",
                        lambda pid, timeout: seen.append(("posix", pid)) or True)

    assert registry._terminate(7, timeout=1, platform="nt") is True
    assert registry._terminate(8, timeout=1, platform="posix") is True
    assert seen == [("nt", 7), ("posix", 8)]


def test_stop_terminates_a_running_model(monkeypatch):
    monkeypatch.setattr(registry, "running",
                        lambda: {"m": {"pid": 4321, "identity": {"start": 1}}})
    monkeypatch.setattr(registry, "_alive", lambda pid, platform=None: True)
    monkeypatch.setattr(registry, "_same_process", lambda pid, identity: True)

    seen = []
    monkeypatch.setattr(registry, "_terminate",
                        lambda pid, timeout=None, platform=None: seen.append(pid) or True)
    monkeypatch.setattr(registry, "_forget", lambda model: seen.append(model))

    out = registry.stop("m")

    assert out == {"ok": True, "model": "m", "stopped": True, "pid": 4321}
    assert seen == [4321, "m"]


def test_stop_is_idempotent_when_nothing_runs(monkeypatch):
    monkeypatch.setattr(registry, "running", lambda: {})
    forgotten = []
    monkeypatch.setattr(registry, "_forget", lambda model: forgotten.append(model))

    out = registry.stop("ghost")

    assert out == {"ok": True, "model": "ghost", "stopped": False}
    assert forgotten == ["ghost"]


@pytest.mark.skipif(os.name != "nt", reason="windows kernel probe")
def test_alive_windows_sees_this_process():
    assert registry._alive(os.getpid()) is True


@pytest.mark.skipif(os.name != "nt", reason="windows kernel probe")
def test_alive_windows_rejects_bogus_pid():
    assert registry._alive(0xFFFFF0) is False


@pytest.mark.skipif(os.name == "nt", reason="posix kernel probe")
def test_alive_posix_sees_this_process():
    assert registry._alive(os.getpid()) is True

def test_proc_state_reads_the_state_letter(tmp_path):
    proc = tmp_path / "proc" / "123"
    proc.mkdir(parents=True)
    (proc / "stat").write_text("123 (sleep 300) Z 1 2 3 4 5 6 7 8 9 10", encoding="utf-8")
    assert registry._proc_state(123, proc_root=str(tmp_path / "proc")) == "Z"


def test_proc_state_survives_a_comm_with_spaces(tmp_path):
    proc = tmp_path / "proc" / "7"
    proc.mkdir(parents=True)
    (proc / "stat").write_text("7 (odd (comm) here) S 1 2", encoding="utf-8")
    assert registry._proc_state(7, proc_root=str(tmp_path / "proc")) == "S"


def test_proc_state_missing_is_none(tmp_path):
    assert registry._proc_state(4242, proc_root=str(tmp_path / "absent")) is None


def test_alive_posix_treats_zombie_as_dead(monkeypatch):
    """A zombie holds a pid but runs nothing: stop() would wait on it forever."""
    monkeypatch.setattr(registry, "_proc_state", lambda pid: "Z")

    def boom(pid, sig):
        raise AssertionError("a zombie must not be probed with a signal")

    monkeypatch.setattr(os, "kill", boom)
    assert registry._alive(4242, platform="posix") is False


def test_reap_does_not_raise_for_a_non_child():
    registry._reap(0xFFFFF0)  # not our child; must be swallowed


@pytest.mark.skipif(os.name == "nt", reason="posix process tree")
def test_terminate_reaps_the_child_and_leaves_no_zombie():
    import subprocess
    import time

    proc = subprocess.Popen(["bash", "-c", "sleep 60 & sleep 60"], start_new_session=True)
    try:
        alive = registry._alive(proc.pid, "posix")
        assert alive is True
        assert registry._terminate(proc.pid, timeout=5, platform="posix") is True
        time.sleep(0.2)
        assert registry._alive(proc.pid, "posix") is False
        assert registry._proc_state(proc.pid) is None, "the child was not reaped"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
