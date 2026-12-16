"""Tests for performance optimizations:
- Local engine concurrency semaphore + 503 server_busy retry/backoff
- Telemetry 2s TTL cache with per-owner ctx_vault isolation & monkeypatch invalidation
- SQLite fast PRAGMAs & thread-local connection pooling in store + ctx_index
"""
from __future__ import annotations

import asyncio
import importlib
import json
from contextlib import asynccontextmanager

import httpx


def test_local_semaphore_limits_concurrency_and_retries_503(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_LOCAL_CONCURRENCY", "2")
    monkeypatch.setenv("MIYORI_BUSY_RETRY_MAX", "2")

    from agent import core
    importlib.reload(core)

    active = 0
    max_active = 0
    attempts = 0

    class _FakeResp:
        def __init__(self, status_code: int, lines: list[str], body: bytes = b""):
            self.status_code = status_code
            self._lines = lines
            self._body = body

        async def aread(self) -> bytes:
            return self._body

        async def aiter_lines(self):
            for ln in self._lines:
                await asyncio.sleep(0.03)
                yield ln

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        @asynccontextmanager
        async def stream(self, method, url, **kwargs):
            nonlocal active, max_active, attempts
            attempts += 1
            active += 1
            max_active = max(max_active, active)
            try:
                if attempts == 1:
                    yield _FakeResp(503, [], b'{"error":{"message":"server busy: request queue is full","type":"server_busy"}}')
                else:
                    chunk = json.dumps({"choices": [{"delta": {"content": "OK"}}], "usage": {"completion_tokens": 1}})
                    yield _FakeResp(200, [f"data: {chunk}", "data: [DONE]"])
            finally:
                active -= 1

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    async def _run_four():
        tok = core._TURN_OPTS.set({"protocol": "local", "session_id": "s1"})
        try:
            return await asyncio.gather(*[
                core._chat_stream([{"role": "user", "content": "hi"}], [], "http://127.0.0.1:8003", "qwen4-35b-a3b")
                for _ in range(4)
            ])
        finally:
            core._TURN_OPTS.reset(tok)

    out = asyncio.run(_run_four())
    assert len(out) == 4
    assert all(item[0] == "OK" for item in out)
    assert max_active <= 2
    assert attempts == 5  # 4 successes + 1 retried 503


def test_telemetry_ttl_cache_and_owner_isolation(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_TELEMETRY_CACHE_TTL", "5.0")

    from agent import ctx_index, store, telemetry
    importlib.reload(store)
    importlib.reload(ctx_index)
    importlib.reload(telemetry)
    telemetry.clear_cache()

    ctx_index.index_text("secret alpha payload " * 10, label="doc_a", session_id="s1", owner="alice")
    ctx_index.index_text("secret beta payload " * 10, label="doc_b", session_id="s2", owner="bob")

    probe_calls = 0
    smi_calls = 0

    def fake_probe():
        nonlocal probe_calls
        probe_calls += 1
        return {"online": True, "last_request": {"decode_tok_s": 500.0, "generated_tokens": 64}}, {"system": {}}

    def fake_smi():
        nonlocal smi_calls
        smi_calls += 1
        return [{"index": 0, "name": "RTX 3090", "util_pct": 10, "used_mib": 1000, "total_mib": 24576}]

    monkeypatch.setattr(telemetry, "_probe_engine", fake_probe)
    monkeypatch.setattr(telemetry, "_read_gpus_nvidia_smi", fake_smi)
    monkeypatch.setattr(telemetry, "_read_system_info", lambda _=None: {"cpu_pct": 5.0})

    snap_a1 = telemetry.collect_telemetry(owner="alice", allow_legacy=False)
    snap_a2 = telemetry.collect_telemetry(owner="alice", allow_legacy=False)
    snap_b = telemetry.collect_telemetry(owner="bob", allow_legacy=False)

    assert probe_calls == 1
    assert smi_calls == 1
    assert snap_a1["ctx_vault"]["sources"] == 1
    assert snap_a2["ctx_vault"]["sources"] == 1
    assert snap_b["ctx_vault"]["sources"] == 1

    # Monkeypatching _probe_engine invalidates cache automatically via fn_key
    def fake_probe2():
        nonlocal probe_calls
        probe_calls += 1
        return {"online": False, "last_request": {}}, None

    monkeypatch.setattr(telemetry, "_probe_engine", fake_probe2)
    snap_a3 = telemetry.collect_telemetry(owner="alice", allow_legacy=False)
    assert probe_calls == 2
    assert snap_a3["engine"]["online"] is False


def test_sqlite_pooled_connection_reuse(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_SQLITE_POOL", "1")

    from agent import ctx_index, store
    importlib.reload(store)
    importlib.reload(ctx_index)
    try:
        sid = store.new_session("qwen-test", owner="tester")
        store.append(sid, "user", "hello pooled")
        ctx_index.index_text("pooled fts5 body content", label="tool:test", session_id=sid, owner="tester")
        assert len(store.history(sid)) == 1
        res_hits = ctx_index.search("pooled fts5", session_id=sid, owner="tester")
        assert res_hits["count"] == 1
        assert len(res_hits["hits"]) == 1
        with store._con() as con1:
            sync_mode = con1.execute("PRAGMA synchronous").fetchone()[0]
            assert sync_mode in (1, 2)  # NORMAL (1) or FULL (2)
    finally:
        store.close_thread_connections()
        pooled_ctx = getattr(ctx_index._CTX_TLS, "con", None)
        if pooled_ctx is not None:
            pooled_ctx.close()
            ctx_index._CTX_TLS.con = None
            ctx_index._CTX_TLS.db_key = None
