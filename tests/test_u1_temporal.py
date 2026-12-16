"""U-1 tests: Temporal Server bridge, /api/workflows/*/temporal/* routes, and compose security."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import store as agent_store, temporal_bridge, workflows as workflows_mod

HERE = Path(__file__).resolve().parent.parent


def test_temporal_bridge_async_lifecycle(monkeypatch) -> None:
    monkeypatch.delenv("MIYORI_TEMPORAL_ADDRESS", raising=False)
    st = temporal_bridge.temporal_status()
    assert st["ok"] is True and st["configured"] is False

    unconf = asyncio.run(temporal_bridge.start_temporal_workflow("wf_1", "Demo", [{"name": "s1"}]))
    assert unconf["ok"] is False and "not configured" in unconf["error"]

    monkeypatch.setenv("MIYORI_TEMPORAL_ADDRESS", "127.0.0.1:7233")
    monkeypatch.setenv("MIYORI_TEMPORAL_NAMESPACE", "default")
    monkeypatch.setenv("MIYORI_TEMPORAL_TASK_QUEUE", "miyori-workflows")

    calls: list[str] = []

    class _FakeStatus:
        name = "RUNNING"

    class _FakeHandle:
        first_execution_run_id = "run_abc123"

        async def describe(self):
            calls.append("describe")
            return type("Desc", (), {"status": _FakeStatus(), "run_id": "run_abc123"})()

        async def cancel(self):
            calls.append("cancel")

    class _FakeClient:
        async def start_workflow(self, wf_name, payload, *, id, task_queue):
            calls.append(f"start:{wf_name}:{id}:{task_queue}:{len(payload['steps'])}")
            return _FakeHandle()

        def get_workflow_handle(self, wf_id):
            calls.append(f"handle:{wf_id}")
            return _FakeHandle()

    async def _factory(_addr, namespace="default"):
        assert namespace == "default"
        return _FakeClient()

    started = asyncio.run(
        temporal_bridge.start_temporal_workflow(
            "wf_1", "Demo", [{"name": "step1"}, {"name": "step2"}], client_factory=_factory
        )
    )
    assert started["ok"] is True and started["run_id"] == "run_abc123"

    desc = asyncio.run(temporal_bridge.describe_temporal_workflow("wf_1", client_factory=_factory))
    assert desc["ok"] is True and desc["status"] == "RUNNING"

    canc = asyncio.run(temporal_bridge.cancel_temporal_workflow("wf_1", client_factory=_factory))
    assert canc["ok"] is True and canc["cancelled"] is True
    assert "start:MiyoriWorkflow:wf_1:miyori-workflows:2" in calls


def test_temporal_api_routes_owner_isolation_and_compose(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_store, "DB", tmp_path / "u1.db")
    monkeypatch.delenv("MIYORI_TEMPORAL_ADDRESS", raising=False)

    wf_alice = workflows_mod.create_workflow("alice", "Long task", [{"name": "step1"}])
    wf_id = wf_alice["id"]

    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "alice"
    try:
        client = TestClient(agent_app.app)
        st = client.get("/api/workflows/temporal/status")
        assert st.status_code == 200 and st.json()["configured"] is False

        r_unconf = client.post(
            f"/api/workflows/{wf_id}/temporal/start",
            headers={"X-Miyori-Request": "1"},
        )
        assert r_unconf.status_code == 503
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)

    # Bob cannot access Alice's workflow
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "bob"
    try:
        client = TestClient(agent_app.app)
        r_bob = client.get(f"/api/workflows/{wf_id}/temporal/status")
        assert r_bob.status_code == 404
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)

    compose_txt = (HERE / "config/temporal/docker-compose.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:7233:7233" in compose_txt
    assert "127.0.0.1:8233:8233" in compose_txt
    assert "/data/temporal.db" in compose_txt
