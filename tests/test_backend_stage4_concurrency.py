"""Stage 4 backend reliability tests: SQLite pool rollback, event-loop offload, OOM guards, and MCP/config races."""
from __future__ import annotations

import asyncio
from contextlib import closing
import io
import json
from pathlib import Path
import sqlite3
import time
import zipfile

from fastapi.testclient import TestClient
import httpx
import pytest


def test_pooled_sqlite_conn_rolls_back_on_error_and_exact_ctx_purge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import ctx_index, store

    db_file = tmp_path / "pool_s4.db"
    monkeypatch.setattr(store, "DB", db_file)
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(ctx_index, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(store, "_SQLITE_POOL_ENABLED", True)
    store.close_thread_connections()

    # 1. Uncaught failure inside BEGIN IMMEDIATE on _PooledConn must rollback on .close()
    raw_sid = store.new_session("default", owner="alice")
    store.create_turn("dup_turn_1", raw_sid, owner="alice")
    with pytest.raises(sqlite3.IntegrityError):
        with closing(store._con()) as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "insert into turns(id, session_id, owner, model, status, steps, error, started, updated, finished, trace_id) "
                "values('dup_turn_1', ?, 'alice', '', 'working', 0, '', 1, 1, NULL, '')",
                (raw_sid,),
            )
            con.commit()

    # Subsequent BEGIN IMMEDIATE on the same pooled thread connection must succeed cleanly (no open transaction!)
    turn2 = store.create_turn("dup_turn_2", raw_sid, owner="alice")
    assert turn2["id"] == "dup_turn_2"
    store.close_thread_connections()

    # 2. ctx_index.purge(session_id=...) deletes ONLY that session, preserving global user docs (session_id='')
    global_doc = ctx_index.index_text("Important global company handbook", label="handbook.md", session_id="", owner="alice")
    sess_doc = ctx_index.index_text("Temporary session tool output", label="tool:read_file", session_id="sess_1", owner="alice")
    other_doc = ctx_index.index_text("Other session output", label="tool:read_file", session_id="sess_2", owner="alice")

    deleted = ctx_index.purge(owner="alice", session_id="sess_1", allow_legacy=False)
    assert deleted == 1
    assert ctx_index.search("handbook", session_id="sess_2", owner="alice")["hits"][0]["source_id"] == global_doc["source_id"]
    assert ctx_index.search("Other session", session_id="sess_2", owner="alice")["hits"][0]["source_id"] == other_doc["source_id"]
    assert ctx_index.search("Temporary session", session_id="sess_1", owner="alice")["hits"] == []

    # 3. Qdrant stale hits whose source_id was purged from SQLite are filtered out, and dim mismatch raises
    monkeypatch.setenv("MIYORI_QDRANT_URL", "http://127.0.0.1:6333")

    class _DimResp:
        status_code = 200
        content = b'{"result":{"config":{"params":{"vectors":{"size":768}}}}}'

        def json(self):
            return {"result": {"config": {"params": {"vectors": {"size": 768}}}}}

    class _DimCli:
        def get(self, *a, **kw):
            return _DimResp()

    with pytest.raises(RuntimeError, match="dimension mismatch"):
        ctx_index._qdrant_ensure_collection(_DimCli(), "http://127.0.0.1:6333", "miyori_ctx", 1024, {})

    monkeypatch.setattr(
        ctx_index,
        "_qdrant_search",
        lambda *_a, **_kw: [
            (0.99, {"source_id": sess_doc["source_id"], "chunk_idx": 0, "label": "ghost", "body": "purged"}),
            (0.85, {"source_id": global_doc["source_id"], "chunk_idx": 0, "label": "handbook.md", "body": "Important global company handbook"}),
        ],
    )
    res_q = ctx_index.search("handbook", session_id="sess_2", owner="alice", embed_fn=lambda xs: [[0.1, 0.2] for _ in xs])
    found_sids = {h["source_id"] for h in res_q["hits"]}
    assert sess_doc["source_id"] not in found_sids
    assert global_doc["source_id"] in found_sids


def test_devices_schema_init_cache_dynamic_offline_and_async_offload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import app as agent_app
    from agent import devices, store

    monkeypatch.setattr(store, "DB", tmp_path / "dev_s4.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(devices, "_INITIALIZED_DBS", set())

    pair = devices.create_pairing("alice", name_hint="MacBook")
    dev = devices.complete_pairing(pair["code"], name="MacBook", platform="darwin")
    assert dev["status"] == "online"
    assert str((tmp_path / "dev_s4.db").resolve()) in devices._INITIALIZED_DBS

    # Stale last_seen older than ONLINE_TTL_S transitions dynamically to offline
    old_ts = time.time() - (devices.ONLINE_TTL_S + 30.0)
    with closing(devices._con()) as con:
        con.execute("update devices set last_seen=? where id=?", (old_ts, dev["id"]))
        con.commit()
    listed = devices.list_devices(owner="alice")
    assert len(listed) == 1 and listed[0]["status"] == "offline"

    # Polling via HTTP authenticates asynchronously and refreshes device back to online
    with TestClient(agent_app.app) as cli:
        r_poll = cli.get(
            "/api/devices/poll?timeout=0.05",
            headers={"Authorization": f"Bearer {dev['token']}"},
        )
        assert r_poll.status_code == 200
    listed2 = devices.list_devices(owner="alice")
    assert listed2[0]["status"] == "online"

