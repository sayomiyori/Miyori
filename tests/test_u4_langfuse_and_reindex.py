"""U-4 & Qdrant backfill tests: Langfuse ingestion/scores/prompts, compose security, and miyori-reindex."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import ctx_index, observability, store as agent_store

HERE = Path(__file__).resolve().parent.parent


def test_backfill_qdrant_migrates_existing_fts_chunks(tmp_path: Path, monkeypatch) -> None:
    import httpx

    monkeypatch.setattr(agent_store, "DB", tmp_path / "bf.db")
    monkeypatch.delenv("MIYORI_QDRANT_URL", raising=False)
    monkeypatch.delenv("MIYORI_EMBED_BASE", raising=False)

    # Index before U-3 Qdrant was enabled
    idx = ctx_index.index_text(
        "--- Page 1 ---\nLegacy pre-Qdrant document.\n\n--- Page 2 ---\nSecond page financial summary.",
        label="legacy_doc.pdf",
        session_id="s_bf",
        owner="alice",
    )
    assert idx["qdrant_upserted"] is False

    # Now enable Qdrant and run backfill_qdrant
    monkeypatch.setenv("MIYORI_QDRANT_URL", "http://127.0.0.1:6333")
    monkeypatch.setenv("MIYORI_QDRANT_COLLECTION", "miyori_bf_test")
    collections: set[str] = set()
    upserted_points: list[dict] = []

    class _Resp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, **_kwargs):
            col = url.rsplit("/", 1)[-1]
            return _Resp(200 if col in collections else 404, {})

        def put(self, url, json=None, **_kwargs):
            if url.endswith("/miyori_bf_test"):
                collections.add("miyori_bf_test")
                return _Resp(200, {"result": True})
            upserted_points.extend((json or {}).get("points") or [])
            return _Resp(200, {"status": "ok"})

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    res = ctx_index.backfill_qdrant(
        batch_size=1,
        embed_fn=lambda texts: [[1.0, 0.0] for _ in texts],
    )
    assert res["ok"] is True
    assert res["sources"] == 1
    assert res["chunks_total"] == 2
    assert res["chunks_upserted"] == 2
    assert len(upserted_points) == 2
    assert {p["payload"]["chunk_idx"] for p in upserted_points} == {0, 1}


def test_langfuse_batch_redaction_and_endpoints(monkeypatch) -> None:
    import httpx

    monkeypatch.delenv("MIYORI_LANGFUSE_HOST", raising=False)
    monkeypatch.delenv("MIYORI_LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("MIYORI_LANGFUSE_SECRET_KEY", raising=False)
    assert observability.langfuse_status()["configured"] is False

    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "qa_lf"
    agent_app.app.dependency_overrides[agent_app.auth_info] = lambda: {"username": "qa_lf", "role": "admin"}
    try:
        client = TestClient(agent_app.app)
        unconf = client.post(
            "/api/observability/langfuse/score",
            json={"trace_id": "t1", "name": "quality", "value": 1.0},
            headers={"X-Miyori-Request": "1"},
        )
        assert unconf.status_code == 503
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)
        agent_app.app.dependency_overrides.pop(agent_app.auth_info, None)

    monkeypatch.setenv("MIYORI_LANGFUSE_HOST", "http://127.0.0.1:3002")
    monkeypatch.setenv("MIYORI_LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("MIYORI_LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.delenv("MIYORI_OTLP_ENDPOINT", raising=False)

    posted: list[tuple[str, dict]] = []

    class _Resp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)
            self.content = self.text.encode("utf-8")

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None, **_kwargs):
            posted.append((url, json or {}))
            return _Resp(200, {"id": "sc_1"})

        def get(self, url, **_kwargs):
            return _Resp(200, {"name": "system_default", "prompt": "Be concise."})

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    span = observability.record_turn_span(
        turn_id="turn_1",
        session_id="sess_1",
        owner="alice",
        model="qwen4-35b-a3b",
        status="done",
        steps=2,
        wall_ms=125.0,
        ttft_ms=35.0,
        decode_tok_s=620.0,
        usage={"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
        error="Authorization: Bearer sk-secret-token-123456",
        async_otlp=False,
    )
    assert any("/api/public/ingestion" in u for u, _ in posted)
    batch = next(p for u, p in posted if "/api/public/ingestion" in u)["batch"]
    assert batch[0]["type"] == "trace-create" and batch[0]["body"]["id"] == span["trace_id"]
    assert batch[1]["type"] == "generation-create"
    assert "sk-secret-token-123456" not in json.dumps(batch)

    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "qa_lf"
    agent_app.app.dependency_overrides[agent_app.auth_info] = lambda: {"username": "qa_lf", "role": "admin"}
    try:
        client = TestClient(agent_app.app)
        st = client.get("/api/observability/langfuse")
        assert st.status_code == 200 and st.json()["configured"] is True

        sc = client.post(
            "/api/observability/langfuse/score",
            json={"trace_id": span["trace_id"], "name": "accuracy", "value": 0.95},
            headers={"X-Miyori-Request": "1"},
        )
        assert sc.status_code == 200 and sc.json()["ok"] is True

        pr = client.get("/api/observability/langfuse/prompt/system_default")
        assert pr.status_code == 200 and pr.json()["prompt"]["prompt"] == "Be concise."
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)
        agent_app.app.dependency_overrides.pop(agent_app.auth_info, None)


def test_langfuse_compose_is_loopback_and_telemetry_off() -> None:
    txt = (HERE / "config/langfuse/docker-compose.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:3002:3000" in txt
    assert "TELEMETRY_ENABLED: 'false'" in txt
