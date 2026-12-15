"""Tests for Phase 2 durable SQLite workflows and bounded subagent concurrency."""
from __future__ import annotations

import asyncio
import importlib
from pathlib import Path

from fastapi.testclient import TestClient


def _setup(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))

    from agent import app as agent_app, core, store, workflows

    importlib.reload(store)
    importlib.reload(workflows)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return agent_app, core, store, workflows


def test_workflow_crash_recovery_and_resume_skips_completed_steps(tmp_path: Path, monkeypatch) -> None:
    _app, _core, _store, workflows = _setup(monkeypatch, tmp_path)

    wf = workflows.create_workflow(
        "alice",
        "Deploy pipeline",
        [
            {"name": "build", "input": {"target": "web"}},
            {"name": "verify", "input": {"target": "api"}},
        ],
        max_concurrency=2,
    )
    wf_id = wf["id"]
    step0 = wf["steps"][0]
    step1 = wf["steps"][1]

    workflows._update_step_status(step0["id"], status="completed", attempts=1, output={"built": True})
    workflows._update_step_status(step1["id"], status="running", attempts=1)
    workflows._set_workflow_status(wf_id, "running")

    recovered = workflows.recover_interrupted_workflows()
    assert recovered >= 2

    paused = workflows.get_workflow(wf_id, owner="alice")
    assert paused is not None
    assert paused["status"] == "paused"
    assert paused["error"] == "interrupted_by_restart"
    assert paused["steps"][0]["status"] == "completed"
    assert paused["steps"][1]["status"] == "paused"

    executed_names: list[str] = []

    async def _exec(step: dict, state: dict):
        executed_names.append(step["name"])
        return {"ok": True, "ran": step["name"]}

    resumed = asyncio.run(workflows.resume_workflow(wf_id, executor=_exec, owner="alice"))
    assert resumed is not None
    assert resumed["status"] == "completed"
    assert executed_names == ["verify"]
    assert resumed["steps"][0]["output"] == {"built": True}
    assert resumed["steps"][1]["status"] == "completed"
    assert resumed["steps"][1]["output"] == {"ok": True, "ran": "verify"}

    after_cancel = workflows.cancel_workflow(wf_id, owner="alice")
    assert after_cancel is not None
    assert after_cancel["status"] == "completed"


def test_bounded_subagent_pool_caps_parallelism() -> None:
    from agent import workflows

    pool = workflows.BoundedSubagentPool(max_concurrency=2)
    active = 0
    peak = 0

    async def _worker(idx: int) -> int:
        nonlocal active, peak
        async with pool.acquire(label=f"w{idx}"):
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.03)
            active -= 1
            return idx

    async def _run() -> list[int]:
        return await asyncio.gather(*(_worker(i) for i in range(6)))

    res = asyncio.run(_run())
    assert res == [0, 1, 2, 3, 4, 5]
    assert peak == 2
    assert pool.snapshot()["active"] == 0


def test_workflow_api_owner_isolation(tmp_path: Path, monkeypatch) -> None:
    agent_app, _core, _store, _workflows = _setup(monkeypatch, tmp_path)
    hdr = {"X-Miyori-Request": "1"}

    with TestClient(agent_app.app) as admin:
        assert admin.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"}).status_code == 200
        assert admin.post("/api/users", headers=hdr, json={"username": "alice", "password": "alice-pass1"}).status_code == 200
        assert admin.post("/api/users", headers=hdr, json={"username": "bob", "password": "bob-pass-12"}).status_code == 200

    alice = TestClient(agent_app.app)
    bob = TestClient(agent_app.app)
    assert alice.post("/api/auth/login", headers=hdr, json={"username": "alice", "password": "alice-pass1"}).status_code == 200
    assert bob.post("/api/auth/login", headers=hdr, json={"username": "bob", "password": "bob-pass-12"}).status_code == 200

    r_create = alice.post(
        "/api/workflows",
        headers=hdr,
        json={"title": "Alice job", "steps": [{"name": "step1"}]},
    )
    assert r_create.status_code == 200
    wf_id = r_create.json()["workflow"]["id"]

    r_list_bob = bob.get("/api/workflows")
    assert r_list_bob.status_code == 200
    assert r_list_bob.json()["workflows"] == []

    assert bob.get(f"/api/workflows/{wf_id}").status_code == 404
    assert bob.post(f"/api/workflows/{wf_id}/cancel", headers=hdr).status_code == 404
    assert bob.post(f"/api/workflows/{wf_id}/resume", headers=hdr).status_code == 404

    r_cancel_alice = alice.post(f"/api/workflows/{wf_id}/cancel", headers=hdr)
    assert r_cancel_alice.status_code == 200
    assert r_cancel_alice.json()["workflow"]["status"] == "cancelled"
