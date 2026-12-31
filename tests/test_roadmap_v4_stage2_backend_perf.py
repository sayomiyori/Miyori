"""Regression tests for Miyori Platform Audit Roadmap v4 — Stage 2 (HAR-261).

Covers:
  1. Single-pass `estimate_tokens` / `_estimate_schema_tokens` in `agent.core.run_turn`.
  2. `ctx_index` BM25 zero-scan fast path, float32 `vec_blob`, `ctx_vec_scope` index, and legacy `vec_json` fallback.
  3. Eight new SQLite indexes in `agent.store` + single-query `resolve_auth_user` + `/api/auth/me` prefs parity.
  4. Consolidated SQLite connection pooling (`store`, `memory_graph`, `devices`, `workflows`, `ctx_index`) + indexed `*_cf`.
  5. Linear `list[str]` + `"".join` tool-argument assembly in `core._chat_stream` and `providers.anthropic_stream`.
  6. Shared `httpx.AsyncClient` / `httpx.Client` pooling, monkeypatch bypass, and lifespan shutdown.
  7. Concurrent `hub.app.api_state` probing + GPU polling.
  8. Event-loop offloading (`asyncio.to_thread`) in `compact_session`, `api_delete_user`, and `api_mcp_catalog*`.
"""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import core, ctx_index, devices, memory_graph, providers, store, tools, workflows
from hub import app as hub_app


def _reset_db(monkeypatch, tmp_path: Path) -> Path:
    db_path = tmp_path / "stage2_perf.sqlite"
    monkeypatch.setattr(store, "DB", db_path)
    for mod in (store, ctx_index, memory_graph, devices, workflows):
        mod._INITIALIZED_DBS.clear()
    store.close_thread_connections()
    return db_path


# ---------------------------------------------------------------- 1. run_turn token estimation

def test_run_turn_caches_schema_and_estimates_once_per_step(monkeypatch, tmp_path: Path) -> None:
    _reset_db(monkeypatch, tmp_path)
    big_schema = [
        {
            "type": "function",
            "function": {
                "name": f"perf_tool_{i}",
                "description": "D" * 300,
                "parameters": {"type": "object", "properties": {"x": {"type": "string"}}},
            },
        }
        for i in range(8)
    ]

    # Exact integer parity between inline schema and precomputed schema_tokens
    sample_msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "Привет, мир!"}]
    stoks = core._estimate_schema_tokens(big_schema)
    assert core.estimate_tokens(sample_msgs, schema=big_schema) == core.estimate_tokens(
        sample_msgs, schema_tokens=stoks,
    )

    est_calls: list[tuple[Any, Any]] = []
    schema_calls = [0]
    orig_est = core.estimate_tokens
    orig_schema_est = core._estimate_schema_tokens

    def _spy_est(messages, schema=None, *, schema_tokens=None):
        est_calls.append((schema, schema_tokens))
        return orig_est(messages, schema=schema, schema_tokens=schema_tokens)

    def _spy_schema_est(schema):
        schema_calls[0] += 1
        return orig_schema_est(schema)

    step_num = [0]

    async def _fake_stream(msgs, schema, base, name, token="", max_tokens=None, **kw):
        step_num[0] += 1
        if step_num[0] == 1:
            return (
                "",
                "",
                [{"id": "tc_1", "type": "function", "function": {"name": "perf_tool_0", "arguments": '{"x":"1"}'}}],
                {"prompt_tokens": 1200, "completion_tokens": 12},
            )
        return "done", "", [], {"prompt_tokens": 1250, "completion_tokens": 8}

    monkeypatch.setattr(core, "estimate_tokens", _spy_est)
    monkeypatch.setattr(core, "_estimate_schema_tokens", _spy_schema_est)
    monkeypatch.setattr(core, "_chat_stream", _fake_stream)
    monkeypatch.setattr(core, "endpoint_info", lambda m: ("http://127.0.0.1:9999", "qwen-test", "", "openai", 65536))
    monkeypatch.setattr(tools, "schemas", lambda: big_schema)
    monkeypatch.setattr(tools, "call", lambda name, args: {"ok": True, "val": args.get("x")})
    monkeypatch.setattr(core, "AUTO_START", False)

    sid = store.new_session("qwen-test")

    async def _noop(ev: dict[str, Any]) -> None:
        pass

    asyncio.run(core.run_turn(sid, "hello", _noop, model="qwen-test", auto_compact=True))
    # Schema is serialized at most once per turn, never on every step
    assert schema_calls[0] == 1
    # Two steps => at most 2 estimate_tokens calls (1 per step, down from 12)
    assert len(est_calls) == 2
    assert all(s is None and st is not None for s, st in est_calls)


def test_auto_compress_returns_same_list_identity_when_unchanged(monkeypatch, tmp_path: Path) -> None:
    _reset_db(monkeypatch, tmp_path)
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]

    async def _noop(ev: dict[str, Any]) -> None:
        pass

    out = asyncio.run(
        core._auto_compress_if_needed(
            "s1",
            msgs,
            _noop,
            "qwen-test",
            "http://127.0.0.1:9999",
            "",
            "",
            False,
            api_ctx_max=65536,
            precomputed_est=50,
            schema_tokens=0.0,
        )
    )
    assert isinstance(out, list)
    assert out is msgs


# ---------------------------------------------------------------- 2. ctx_index BM25 skip + float32 BLOB

def test_ctx_search_bm25_skips_ctx_chunk_vec_scan(monkeypatch, tmp_path: Path) -> None:
    _reset_db(monkeypatch, tmp_path)
    monkeypatch.delenv("MIYORI_EMBED_BASE", raising=False)
    monkeypatch.delenv("MIYORI_QDRANT_URL", raising=False)
    monkeypatch.delenv("MIYORI_RERANK_BASE", raising=False)

    ctx_index.index_text(
        "Alpha beta gamma diagnostic report line 1\nDelta epsilon line 2",
        label="diag.log",
        session_id="sess1",
        owner="alice",
    )

    traced_sql: list[str] = []
    orig_con = ctx_index._con

    def _traced_con():
        con = orig_con()
        con.set_trace_callback(traced_sql.append)
        return con

    monkeypatch.setattr(ctx_index, "_con", _traced_con)
    res = ctx_index.search("diagnostic", session_id="sess1", owner="alice")
    assert res["ok"] is True
    assert res["mode"] == "bm25"
    assert res["count"] >= 1
    assert not any("ctx_chunk_vec" in sql for sql in traced_sql), f"Unexpected vec scan in BM25 mode: {traced_sql}"


def test_ctx_index_float32_blob_scope_index_and_legacy_json_fallback(monkeypatch, tmp_path: Path) -> None:
    db_path = _reset_db(monkeypatch, tmp_path)
    monkeypatch.delenv("MIYORI_QDRANT_URL", raising=False)
    monkeypatch.delenv("MIYORI_RERANK_BASE", raising=False)

    def _fake_embed(texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            low = t.lower()
            if "database" in low or "sqlite" in low:
                out.append([1.0, 0.0, 0.0, 0.0])
            else:
                out.append([0.0, 1.0, 0.0, 0.0])
        return out

    idx_res = ctx_index.index_text(
        "SQLite WAL tuning and database indexing guide",
        label="db_guide.md",
        session_id="s_vec",
        owner="alice",
        embed_fn=_fake_embed,
    )
    assert idx_res["embedded"] is True
    sid = idx_res["source_id"]

    # Verify float32 BLOB storage, empty vec_json, owner/session_id populated, and index plan
    with sqlite3.connect(db_path) as raw:
        raw.row_factory = sqlite3.Row
        row = raw.execute(
            "SELECT owner, session_id, dim, vec_json, vec_blob, typeof(vec_blob) AS t FROM ctx_chunk_vec WHERE source_id=?",
            (sid,),
        ).fetchone()
        assert row is not None
        assert row["owner"] == "alice"
        assert row["session_id"] == "s_vec"
        assert row["dim"] == 4
        assert row["vec_json"] == ""
        assert row["t"] == "blob"
        assert len(row["vec_blob"]) == 16  # 4 float32 values

        plan = " ".join(
            str(r[3])
            for r in raw.execute(
                "EXPLAIN QUERY PLAN SELECT source_id, chunk_idx, vec_blob, vec_json "
                "FROM ctx_chunk_vec WHERE owner=? AND (session_id=? OR session_id='')",
                ("alice", "s_vec"),
            ).fetchall()
        )
        assert "ctx_vec_scope" in plan

        # Insert a legacy vec_json-only row (vec_blob IS NULL) for backward compatibility
        raw.execute(
            "INSERT INTO ctx_sources(id, session_id, owner, label, raw_bytes, context_bytes, chunk_count, created) "
            "VALUES('legacy_src', 's_vec', 'alice', 'legacy.txt', 20, 20, 1, 1.0)"
        )
        raw.execute(
            "INSERT INTO ctx_fts(source_id, chunk_idx, session_id, owner, label, body) "
            "VALUES('legacy_src', 0, 's_vec', 'alice', 'legacy.txt', 'legacy vector payload')"
        )
        raw.execute(
            "INSERT INTO ctx_chunk_vec(source_id, chunk_idx, owner, session_id, model, dim, vec_json, vec_blob) "
            "VALUES('legacy_src', 0, 'alice', 's_vec', 'legacy', 4, ?, NULL)",
            (json.dumps([0.95, 0.05, 0.0, 0.0]),),
        )
        raw.commit()

    # Hybrid search finds both blob-backed and legacy vec_json-backed chunks, isolated to alice
    res = ctx_index.search("database", session_id="s_vec", owner="alice", embed_fn=_fake_embed)
    assert res["mode"] == "hybrid"
    assert res["vector_backend"] == "sqlite"
    found_sids = {h["source_id"] for h in res["hits"]}
    assert sid in found_sids
    assert "legacy_src" in found_sids

    # Bob must not see alice's vectors
    res_bob = ctx_index.search("database", session_id="s_vec", owner="bob", embed_fn=_fake_embed)
    assert res_bob["count"] == 0


def test_ctx_index_migrates_legacy_vec_table_and_backfills_scope(monkeypatch, tmp_path: Path) -> None:
    db_path = _reset_db(monkeypatch, tmp_path)
    # Create an old-schema DB without owner/session_id/vec_blob on ctx_chunk_vec
    with sqlite3.connect(db_path) as raw:
        raw.execute("""CREATE TABLE ctx_sources(
            id TEXT PRIMARY KEY, session_id TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL DEFAULT '',
            label TEXT NOT NULL DEFAULT '', raw_bytes INTEGER NOT NULL DEFAULT 0,
            context_bytes INTEGER NOT NULL DEFAULT 0, chunk_count INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL)""")
        raw.execute("""CREATE TABLE ctx_chunk_vec(
            source_id TEXT NOT NULL, chunk_idx INTEGER NOT NULL, model TEXT NOT NULL DEFAULT '',
            dim INTEGER NOT NULL DEFAULT 0, vec_json TEXT NOT NULL, PRIMARY KEY(source_id, chunk_idx))""")
        raw.execute("INSERT INTO ctx_sources VALUES('s_old', 'chat1', 'carol', 'old.md', 10, 10, 1, 1.0)")
        raw.execute("INSERT INTO ctx_chunk_vec VALUES('s_old', 0, 'm', 2, '[1.0, 0.0]')")
        raw.commit()

    ctx_index._INITIALIZED_DBS.clear()
    with closing(ctx_index._con()) as con:
        row = con.execute(
            "SELECT owner, session_id, vec_blob FROM ctx_chunk_vec WHERE source_id='s_old'"
        ).fetchone()
    assert row["owner"] == "carol"
    assert row["session_id"] == "chat1"
    assert row["vec_blob"] is None


# ---------------------------------------------------------------- 3. store indexes + single-query auth

def test_store_indexes_and_single_query_resolve_auth_user(monkeypatch, tmp_path: Path) -> None:
    db_path = _reset_db(monkeypatch, tmp_path)
    pw = secrets.token_hex(12)
    store.create_user("diana", pw, role="member", display_name="Diana")
    store.set_user_prefs("diana", {"theme": "dark", "effort": "high"})
    tok = store.issue_auth_token("diana")

    expected_indexes = {
        "sess_owner_upd",
        "sess_project",
        "mem_owner_scope",
        "proj_owner_upd",
        "turns_owner_started",
        "turns_trace_id",
        "auth_sess_expires",
        "auth_sess_user",
    }
    with sqlite3.connect(db_path) as raw:
        actual_indexes = {
            r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        assert expected_indexes.issubset(actual_indexes)

        plan_sess = " ".join(
            str(r[3])
            for r in raw.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM sessions WHERE owner=? ORDER BY updated DESC LIMIT 20",
                ("diana",),
            ).fetchall()
        )
        assert "sess_owner_upd" in plan_sess

        plan_trace = " ".join(
            str(r[3])
            for r in raw.execute(
                "EXPLAIN QUERY PLAN SELECT 1 FROM turns WHERE trace_id=? LIMIT 1",
                ("tr_1",),
            ).fetchall()
        )
        assert "turns_trace_id" in plan_trace

    # Count SQL statements executed by resolve_auth_user
    stmts: list[str] = []
    orig_con = store._con

    def _traced_store_con():
        con = orig_con()
        con.set_trace_callback(stmts.append)
        return con

    monkeypatch.setattr(store, "_con", _traced_store_con)
    u_fast = store.resolve_auth_user(tok, admin_user="admin", include_prefs=False)
    assert u_fast is not None
    assert u_fast["username"] == "diana"
    assert u_fast["role"] == "member"
    assert u_fast["display_name"] == "Diana"
    assert u_fast["prefs"] == {}
    select_stmts = [s for s in stmts if s.strip().lower().startswith("select")]
    assert len(select_stmts) == 1

    u_full = store.resolve_auth_user(tok, admin_user="admin", include_prefs=True)
    assert u_full is not None
    assert u_full["prefs"] == {"theme": "dark", "effort": "high"}

    # Expired token returns None and is purged
    with sqlite3.connect(db_path) as raw:
        raw.execute("UPDATE auth_sessions SET expires = 1.0 WHERE username = 'diana'")
        raw.commit()
    assert store.resolve_auth_user(tok, admin_user="admin") is None


def test_api_me_preserves_prefs_with_cookie_auth(monkeypatch, tmp_path: Path) -> None:
    _reset_db(monkeypatch, tmp_path)
    admin_pw = secrets.token_hex(12)
    user_pw = secrets.token_hex(12)
    monkeypatch.setattr(agent_app, "USER", "admin")
    monkeypatch.setattr(agent_app, "PASS", admin_pw)
    store.create_user("erin", user_pw, role="member", display_name="Erin")
    store.set_user_prefs("erin", {"lang": "ru", "compact": True})
    tok = store.issue_auth_token("erin")

    with TestClient(agent_app.app) as client:
        client.cookies.set(agent_app.COOKIE_NAME, tok)
        resp = client.get("/api/auth/me", headers={"X-Miyori-Request": "1"})
        assert resp.status_code == 200
        body = resp.json()["user"]
        assert body["username"] == "erin"
        assert body["prefs"] == {"lang": "ru", "compact": True}


# ---------------------------------------------------------------- 4. SQLite pooling + memory_graph *_cf

def test_sqlite_pool_consolidation_and_memory_graph_cf_indexes(monkeypatch, tmp_path: Path) -> None:
    db_path = _reset_db(monkeypatch, tmp_path)
    monkeypatch.setattr(store, "_SQLITE_POOL_ENABLED", True)
    try:
        c_store = store._con()
        c_kg = memory_graph._con()
        c_dev = devices._con()
        c_wf = workflows._con()
        c_ctx = ctx_index._con()
        assert c_store._raw is c_kg._raw is c_dev._raw is c_wf._raw is c_ctx._raw
        for c in (c_store, c_kg, c_dev, c_wf, c_ctx):
            c.close()

        # Cyrillic case-insensitive superseding and indexed lookup
        f1 = memory_graph.assert_fact("alice", "Сервер БД", "Порт", "5432")
        f2 = memory_graph.assert_fact("alice", "сервер бд", "порт", "5433")
        assert f2["superseded_count"] == 1
        assert f1["id"] != f2["id"]

        q = memory_graph.query_graph("alice", subject="СЕРВЕР БД", predicate="ПОРТ")
        assert q["count"] == 1
        assert q["facts"][0]["object"] == "5433"

        with sqlite3.connect(db_path) as raw:
            plan_ent = " ".join(
                str(r[3])
                for r in raw.execute(
                    "EXPLAIN QUERY PLAN SELECT id FROM kg_entities WHERE owner=? AND name_cf=?",
                    ("alice", "сервер бд"),
                ).fetchall()
            )
            assert "kg_ent_owner_cf" in plan_ent

            plan_fact = " ".join(
                str(r[3])
                for r in raw.execute(
                    "EXPLAIN QUERY PLAN SELECT * FROM kg_facts WHERE owner=? AND subject_cf=? AND predicate_cf=? AND valid_to IS NULL",
                    ("alice", "сервер бд", "порт"),
                ).fetchall()
            )
            assert "kg_facts_owner_cf" in plan_fact
    finally:
        store.close_thread_connections()


# ---------------------------------------------------------------- 5. Linear tool-argument assembly

def test_linear_tool_argument_assembly_openai_and_anthropic(monkeypatch) -> None:
    chunks = [f'"{i}": {i}, ' for i in range(400)]
    expected_args = "{" + "".join(chunks) + '"end": true}'

    # OpenAI SSE stream in core._chat_stream
    oai_lines = [
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_oai","function":{"name":"write_file","arguments":"{"}}]}}]}',
        *[
            f'data: {json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ch}}]}}]})}'
            for ch in chunks
        ],
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"end\\": true}"}}]}}]}',
        "data: [DONE]",
    ]

    class _FakeResp:
        status_code = 200

        def __init__(self, lines: list[str]):
            self._lines = lines

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            for ln in self._lines:
                yield ln

    class _FakeClient:
        def __init__(self, lines: list[str]):
            self._lines = lines

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            return _FakeResp(self._lines)

    monkeypatch.setattr(core.httpx, "AsyncClient", lambda **kw: _FakeClient(oai_lines))
    _, _, oai_calls, _ = asyncio.run(
        core._chat_stream(
            [{"role": "user", "content": "test"}],
            [],
            "http://127.0.0.1:8003",
            "qwen-test",
        )
    )
    assert len(oai_calls) == 1
    assert oai_calls[0]["function"]["arguments"] == expected_args
    assert json.loads(oai_calls[0]["function"]["arguments"])["end"] is True

    # Anthropic SSE stream in providers.stream_anthropic
    anth_lines = [
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"thinking","thinking":"A","signature":"S"}}',
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"BC"}}',
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"signature_delta","signature":"IG"}}',
        'data: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"tu_1","name":"write_file"}}',
        'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{"}}',
        *[
            f'data: {json.dumps({"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": ch}})}'
            for ch in chunks
        ],
        'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"\\"end\\": true}"}}',
    ]
    monkeypatch.setattr(providers.httpx, "AsyncClient", lambda **kw: _FakeClient(anth_lines))
    monkeypatch.setattr(providers.security, "validate_provider_base_url", lambda u: u)
    _, reasoning, anth_calls, _ = asyncio.run(
        providers.stream_anthropic(
            [{"role": "user", "content": "test"}],
            [],
            "https://api.anthropic.com",
            "claude-test",
            "tok",
            1024,
        )
    )
    assert reasoning == "BC"
    assert len(anth_calls) == 1
    assert anth_calls[0]["function"]["arguments"] == expected_args
    assert anth_calls[0]["_anthropic_thinking"][0]["thinking"] == "ABC"
    assert anth_calls[0]["_anthropic_thinking"][0]["signature"] == "SIG"


# ---------------------------------------------------------------- 6. Pooled httpx clients + shutdown

def test_http_client_pools_reuse_and_shutdown() -> None:
    async def _check_async_pools() -> None:
        # core pool
        async with core._http_client("http://127.0.0.1:8003/v1/chat/completions") as c1:
            async with core._http_client("http://127.0.0.1:8003/v1/chat/completions") as c2:
                assert c1 is c2
        async with core._http_client("https://example.com/v1/chat/completions") as c_ext:
            assert c_ext is not c1
        await core.shutdown_http_clients()
        assert c1.is_closed and c_ext.is_closed

        # providers pool
        async with providers._http_client("http://127.0.0.1:8003", "stream") as p1:
            async with providers._http_client("http://127.0.0.1:8003", "stream") as p2:
                assert p1 is p2
        async with providers._http_client("http://127.0.0.1:8003", "probe") as p_probe:
            assert p_probe is not p1
        await providers.shutdown_http_clients()
        assert p1.is_closed and p_probe.is_closed

        # hub pool
        async with hub_app._http_client("http://127.0.0.1:8003", "probe") as h1:
            async with hub_app._http_client("http://127.0.0.1:8003", "probe") as h2:
                assert h1 is h2
        await hub_app.shutdown_http_clients()
        assert h1.is_closed

    asyncio.run(_check_async_pools())

    # ctx_index sync pool
    with ctx_index._sync_http_client("http://127.0.0.1:6333", timeout=15.0) as s1:
        with ctx_index._sync_http_client("http://127.0.0.1:6333", timeout=15.0) as s2:
            assert s1 is s2
    ctx_index.shutdown_http_clients()
    assert s1.is_closed


# ---------------------------------------------------------------- 7. hub api_state concurrency

def test_hub_api_state_runs_probes_and_gpu_concurrently(monkeypatch) -> None:
    targets = [{"id": f"t{i}", "base": f"http://127.0.0.1:900{i}"} for i in range(3)]
    monkeypatch.setattr(hub_app, "TARGETS", targets)

    async def _slow_probe(t: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0.15)
        return {"id": t["id"], "online": True}

    def _slow_gpu() -> list[dict[str, str]]:
        time.sleep(0.15)
        return [{"index": "0", "name": "MockGPU", "used": "100", "total": "24000", "util": "5"}]

    monkeypatch.setattr(hub_app, "probe", _slow_probe)
    monkeypatch.setattr(hub_app, "gpu", _slow_gpu)

    t0 = time.perf_counter()
    resp = asyncio.run(hub_app.api_state(_="admin"))
    elapsed = time.perf_counter() - t0
    data = json.loads(resp.body.decode("utf-8"))
    assert len(data["cards"]) == 3
    assert len(data["gpu"]) == 1
    # Sequential would be >= 0.60s; concurrent gather should finish near ~0.15s
    assert elapsed < 0.45, f"Expected concurrent execution (<0.45s), took {elapsed:.3f}s"


# ---------------------------------------------------------------- 8. Event-loop offloading

def test_sync_heavy_handlers_offload_to_worker_thread(monkeypatch, tmp_path: Path) -> None:
    _reset_db(monkeypatch, tmp_path)
    main_tid = threading.get_ident()
    observed: dict[str, int] = {}

    # 8a. compact_session offloads store reads & writes
    sid = store.new_session("qwen-test")
    for i in range(8):
        store.append(sid, "user" if i % 2 == 0 else "assistant", f"msg {i}")

    orig_history = store.history
    orig_replace = store.replace_with_summary

    def _spy_history(*args, **kwargs):
        observed["compact_read"] = threading.get_ident()
        return orig_history(*args, **kwargs)

    def _spy_replace(*args, **kwargs):
        observed["compact_write"] = threading.get_ident()
        return orig_replace(*args, **kwargs)

    async def _fake_summarize(*args, **kwargs):
        return "## Goal & Constraints\nOk", []

    monkeypatch.setattr(store, "history", _spy_history)
    monkeypatch.setattr(store, "replace_with_summary", _spy_replace)
    monkeypatch.setattr(core, "_summarize_older", _fake_summarize)
    monkeypatch.setattr(core, "endpoint_info", lambda m: ("http://127.0.0.1:9999", "qwen-test", "", "openai", 65536))

    res = asyncio.run(core.compact_session(sid, model="qwen-test", keep_tail=2))
    assert res["ok"] is True and res["compacted"] is True
    assert observed["compact_read"] != main_tid
    assert observed["compact_write"] != main_tid

    # 8b. api_delete_user offloads revoke + purge
    monkeypatch.setattr(agent_app, "USER", "admin")
    monkeypatch.setattr(core, "WORKSPACE", tmp_path / "ws")
    store.create_user("frank", secrets.token_hex(12), role="member")

    orig_revoke = store.revoke_user_account
    orig_purge = store.purge_owner_data

    def _spy_revoke(u: str) -> bool:
        observed["delete_revoke"] = threading.get_ident()
        return orig_revoke(u)

    def _spy_purge(u: str):
        observed["delete_purge"] = threading.get_ident()
        return orig_purge(u)

    monkeypatch.setattr(store, "revoke_user_account", _spy_revoke)
    monkeypatch.setattr(store, "purge_owner_data", _spy_purge)

    del_resp = asyncio.run(agent_app.api_delete_user("frank", info={"username": "admin", "role": "admin"}))
    assert del_resp.status_code == 200
    assert observed["delete_revoke"] != main_tid
    assert observed["delete_purge"] != main_tid

    # 8c. api_mcp_catalog & api_mcp_catalog_toggle offload file I/O
    mcp_dir = tmp_path / "ws" / "mcp"
    mcp_dir.mkdir(parents=True, exist_ok=True)
    cat_file = mcp_dir / "servers.json"
    cat_file.write_text(
        json.dumps({"servers": {"demo": {"url": "http://127.0.0.1:9999/mcp", "disabled": True}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_app, "_mcp_catalog_source", lambda: cat_file)
    monkeypatch.setattr(core, "MCP_CONFIG", tmp_path / "mcp.json")

    orig_sync_cfg = agent_app._sync_mcp_config_from_catalog

    def _spy_sync_cfg(*args, **kwargs):
        observed["mcp_toggle_sync"] = threading.get_ident()
        return orig_sync_cfg(*args, **kwargs)

    async def _fake_reload_mcp():
        return {"servers": []}

    monkeypatch.setattr(agent_app, "_sync_mcp_config_from_catalog", _spy_sync_cfg)
    monkeypatch.setattr(core, "reload_mcp", _fake_reload_mcp)

    cat_resp = asyncio.run(agent_app.api_mcp_catalog(_="admin"))
    assert cat_resp.status_code == 200
    assert json.loads(cat_resp.body.decode("utf-8"))["servers"][0]["name"] == "demo"

    tog_resp = asyncio.run(
        agent_app.api_mcp_catalog_toggle(
            "demo",
            agent_app.ToggleIn(enabled=True),
            info={"username": "admin", "role": "admin"},
        )
    )
    assert tog_resp.status_code == 200
    assert observed["mcp_toggle_sync"] != main_tid


# ---------------------------------------------------------------- 9. Adversarial review regressions

def test_db_recreate_reinitializes_submodules_and_evicts_stale_pool(monkeypatch, tmp_path: Path) -> None:
    db_path = _reset_db(monkeypatch, tmp_path)
    monkeypatch.setattr(store, "_SQLITE_POOL_ENABLED", True)
    try:
        # 1. Initialize all 5 modules on the first DB file
        store.new_session("qwen-test", owner="alice")
        ctx_index.index_text("first db text", label="a.txt", session_id="s1", owner="alice")
        memory_graph.assert_fact("alice", "Node", "role", "primary")
        devices.list_devices(owner="alice")
        workflows.list_workflows(owner="alice")

        # 2. Close pool so Windows allows deleting/replacing the DB file, then remove DB file
        # WITHOUT clearing submodule _INITIALIZED_DBS sets
        store.close_thread_connections()
        for suf in ("", "-wal", "-shm"):
            p = Path(f"{db_path}{suf}")
            if p.exists():
                p.unlink()

        # 3. Call store._con() FIRST so db_path.exists() is already True before submodules run
        store.new_session("qwen-test", owner="bob")
        assert db_path.exists()

        # 4. Every dependent module must detect the new DB generation/inode and create its tables
        assert devices.list_devices(owner="bob") == []
        assert workflows.list_workflows(owner="bob") == []
        fact = memory_graph.assert_fact("bob", "Node", "role", "secondary")
        assert fact["ok"] is True
        idx = ctx_index.index_text("second db text", label="b.txt", session_id="s2", owner="bob")
        assert idx["ok"] is True
    finally:
        store.close_thread_connections()


def test_pooled_http_clients_do_not_leak_cookies_across_requests() -> None:
    from agent import security

    seen_cookie_headers: list[str | None] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_cookie_headers.append(request.headers.get("cookie"))
        return httpx.Response(
            200,
            headers={"Set-Cookie": "session_affinity=userA_secret_cookie; Path=/; HttpOnly"},
            json={"ok": True},
        )

    transport = httpx.MockTransport(_handler)
    with httpx.Client(transport=transport, cookies=security.noop_cookie_jar()) as cli:
        r1 = cli.get("https://api.example.com/v1/test")
        r2 = cli.get("https://api.example.com/v1/test")
        assert r1.status_code == 200 and r2.status_code == 200
        assert len(cli.cookies) == 0
    assert seen_cookie_headers == [None, None]

    # Verify pooled factories also wire noop cookie policy
    async def _check_factory_jars() -> None:
        async with core._http_client("http://127.0.0.1:8003/v1/chat/completions") as c:
            assert isinstance(c.cookies.jar._policy, security._NoopCookiePolicy)
        async with providers._http_client("http://127.0.0.1:8003", "stream") as p:
            assert isinstance(p.cookies.jar._policy, security._NoopCookiePolicy)
        async with hub_app._http_client("http://127.0.0.1:8003", "probe") as h:
            assert hasattr(h.cookies.jar._policy, "set_ok")
            assert h.cookies.jar._policy.set_ok(None, None) is False
        await core.shutdown_http_clients()
        await providers.shutdown_http_clients()
        await hub_app.shutdown_http_clients()

    asyncio.run(_check_factory_jars())
    with ctx_index._sync_http_client("http://127.0.0.1:6333", timeout=15.0) as sc:
        assert isinstance(sc.cookies.jar._policy, security._NoopCookiePolicy)
    ctx_index.shutdown_http_clients()


def test_concurrent_api_mcp_catalog_toggle_has_no_lost_updates_or_tmp_leaks(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(agent_app, "USER", "admin")
    monkeypatch.setattr(core, "WORKSPACE", tmp_path / "ws")
    mcp_dir = tmp_path / "ws" / "mcp"
    mcp_dir.mkdir(parents=True, exist_ok=True)
    cat_file = mcp_dir / "servers.json"
    cat_file.write_text(
        json.dumps({
            "servers": {
                "srv_a": {"url": "http://127.0.0.1:9901/mcp", "disabled": True},
                "srv_b": {"url": "http://127.0.0.1:9902/mcp", "disabled": True},
            }
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_app, "_mcp_catalog_source", lambda: cat_file)
    mcp_cfg = tmp_path / "mcp.json"
    monkeypatch.setattr(core, "MCP_CONFIG", mcp_cfg)

    async def _fake_reload_mcp():
        await asyncio.sleep(0.02)
        return {"servers": []}

    monkeypatch.setattr(core, "reload_mcp", _fake_reload_mcp)

    async def _run_concurrent() -> None:
        r1, r2 = await asyncio.gather(
            agent_app.api_mcp_catalog_toggle(
                "srv_a", agent_app.ToggleIn(enabled=True), info={"username": "admin", "role": "admin"},
            ),
            agent_app.api_mcp_catalog_toggle(
                "srv_b", agent_app.ToggleIn(enabled=True), info={"username": "admin", "role": "admin"},
            ),
        )
        assert r1.status_code == 200 and r2.status_code == 200

    asyncio.run(_run_concurrent())
    final_catalog = json.loads(cat_file.read_text(encoding="utf-8"))["servers"]
    assert final_catalog["srv_a"]["disabled"] is False
    assert final_catalog["srv_b"]["disabled"] is False
    final_mcp = json.loads(mcp_cfg.read_text(encoding="utf-8"))["servers"]
    assert "srv_a" in final_mcp and "srv_b" in final_mcp
    assert list(mcp_dir.glob("*.tmp")) == []
    assert list(tmp_path.glob("*.tmp")) == []

