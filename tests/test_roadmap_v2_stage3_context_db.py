"""Roadmap v2 Stage 3 tests: Cyrillic 524K token accuracy, 4 compaction fixes, KV-cache prefix order, DB purge/retention, MCP sidecars & traceproxy."""

from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path
import sqlite3
import sys
import time
import types
from typing import Any

from fastapi.testclient import TestClient
import pytest

from agent import core, ctx_index, mcp as mcp_mod, prompts as prompts_mod, store, workflows
from traceproxy import aggregator


def _install_fake_mcp(monkeypatch: pytest.MonkeyPatch) -> None:
    if importlib.util.find_spec("mcp") is not None:
        return

    class _DummyFastMCP:
        def __init__(self, *a, **kw) -> None:
            pass

        def tool(self, *a, **kw):
            return lambda fn: fn

        def run(self, *a, **kw) -> None:
            pass

    mcp_pkg = types.ModuleType("mcp")
    mcp_srv_pkg = types.ModuleType("mcp.server")
    mcp_fast = types.ModuleType("mcp.server.fastmcp")
    mcp_fast.FastMCP = _DummyFastMCP  # type: ignore[attr-defined]
    mcp_fast.Image = None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", mcp_pkg)
    monkeypatch.setitem(sys.modules, "mcp.server", mcp_srv_pkg)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", mcp_fast)


def test_cyrillic_token_estimate_and_schema_budget_accounting(monkeypatch: pytest.MonkeyPatch) -> None:
    ascii_msg = [{"role": "user", "content": "A" * 3500}]
    cyr_msg = [{"role": "user", "content": "Я" * 3500}]
    est_ascii = core.estimate_tokens(ascii_msg)
    est_cyr = core.estimate_tokens(cyr_msg)
    # Cyrillic must be estimated ~2x higher than same-length ASCII
    assert est_cyr > est_ascii * 1.9

    fake_schema = [
        {"type": "function", "function": {"name": f"t{i}", "description": "D" * 350, "parameters": {"type": "object"}}}
        for i in range(10)
    ]
    est_no_schema = core.estimate_tokens(ascii_msg)
    est_with_schema = core.estimate_tokens(ascii_msg, schema=fake_schema)
    assert est_with_schema - est_no_schema > 900

    # _context_budget rejects when messages + schema exceed working window
    budget_ok, err_ok = core._context_budget("test-m", ascii_msg, api_ctx_max=1800, schema=[])
    assert err_ok is None and budget_ok > 0
    budget_bad, err_bad = core._context_budget("test-m", ascii_msg, api_ctx_max=1800, schema=fake_schema)
    assert budget_bad == 0 and err_bad is not None and "context_exceeds_model_limit" in err_bad


def test_compaction_fixes_tool_calls_touched_files_source_id_and_antithrash(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(store, "DB", tmp_path / "sessions.sqlite")
    store.close_thread_connections()

    # 1. Tier 1 masking preserves source_id='ctx_...' in both core and store
    sid = store.new_session("qwen-test")
    big_tool_body = (
        ("Z" * 1500)
        + "\n[Context Vault FTS5: indexed as source_id='ctx_abc12345'. Call ctx_search(source_id='ctx_abc12345')]\n"
        + ("W" * 500)
    )
    store.append(sid, "user", "Check logs")
    store.append(sid, "assistant", "", {"tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"app.log"}'}}]})
    store.append(sid, "tool", big_tool_body, {"tool_call_id": "c1", "name": "read_file"})
    store.append(sid, "assistant", "Checked")
    store.append(sid, "user", "Tail")
    store.append(sid, "assistant", "Tail reply")

    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "Check logs"},
        {"role": "tool", "name": "read_file", "content": big_tool_body},
        {"role": "user", "content": "Tail"},
    ]
    masked_msgs, mcount = core._mask_old_tool_observations(msgs, keep_tail=1)
    assert mcount == 1
    assert "source_id='ctx_abc12345'" in masked_msgs[2]["content"]

    db_masked = store.mask_stored_tool_outputs(sid, keep_tail=2, min_chars=400)
    assert db_masked == 1
    db_tool_msg = [m for m in store.history(sid) if m["role"] == "tool"][0]
    assert "source_id='ctx_abc12345'" in db_tool_msg["content"]

    # 2. _summarize_older preserves tool_calls even when assistant content is empty
    seen_summary_inputs: list[str] = []

    async def _fake_chat_stream(prompt_msgs, schema, base, name, token="", max_tokens=None):
        seen_summary_inputs.append(str(prompt_msgs[1]["content"]))
        return "## Goal & Constraints\nKeep API.\n## Active Work & Next Steps\nDone.", "", [], {}

    monkeypatch.setattr(core, "_chat_stream", _fake_chat_stream)
    older = [
        {"role": "user", "content": "Edit config"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "tc1", "type": "function", "function": {"name": "edit_file", "arguments": '{"path":"agent/core.py"}'}}
            ],
        },
        {"role": "tool", "name": "edit_file", "content": '{"ok": true}'},
    ]
    asyncio.run(core._summarize_older(older, "http://127.0.0.1:9999", "qwen", "", 65536))
    assert seen_summary_inputs and "edit_file" in seen_summary_inputs[0]
    assert "agent/core.py" in seen_summary_inputs[0]

    # 3. Mid-turn extra_touched_files & <10% anti-thrash cooldown
    compact_calls = 0

    async def _fake_verbose_summary(prompt_msgs, schema, base, name, token="", max_tokens=None):
        nonlocal compact_calls
        compact_calls += 1
        seen_summary_inputs.append(str(prompt_msgs[1]["content"]))
        # Return a summary almost as large as input (< 10% reduction) to trigger anti-thrash
        return "## Goal & Constraints\n" + ("K" * 3800), "", [], {}

    monkeypatch.setattr(core, "_chat_stream", _fake_verbose_summary)
    monkeypatch.setattr(core, "AUTO_COMPACT_KEEP_TAIL", 2)
    monkeypatch.setattr(core, "AUTO_COMPACT_THRESHOLD", 0.50)

    cstate: dict[str, int] = {}
    turn_msgs = [
        {"role": "system", "content": "S" * 400},
        {"role": "user", "content": "U1 " + ("A" * 2000)},
        {"role": "assistant", "content": "A1 " + ("B" * 2000)},
        {"role": "user", "content": "Recent"},
        {"role": "assistant", "content": "Recent reply"},
    ]

    async def _noop_emit(ev: dict[str, Any]):
        pass

    res1 = asyncio.run(
        core._auto_compress_if_needed(
            sid,
            turn_msgs,
            _noop_emit,
            "qwen-test",
            "http://127.0.0.1:9999",
            "",
            "",
            stateful=True,
            api_ctx_max=2000,
            extra_touched_files={"agent/new_midturn_file.py"},
            compact_state=cstate,
        )
    )
    assert compact_calls == 1
    assert "agent/new_midturn_file.py" in seen_summary_inputs[-1]
    assert "min_next_tokens" in cstate

    # Immediate second call without significant growth is skipped by anti-thrash cooldown
    res2 = asyncio.run(
        core._auto_compress_if_needed(
            sid,
            res1,
            _noop_emit,
            "qwen-test",
            "http://127.0.0.1:9999",
            "",
            "",
            stateful=True,
            api_ctx_max=2000,
            compact_state=cstate,
        )
    )
    assert compact_calls == 1
    assert res2 == res1


def test_kv_cache_prefix_order_and_memory_sorting(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(store, "DB", tmp_path / "sessions.sqlite")
    store.close_thread_connections()

    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text("# Static AGENTS rules\nNever break 524K.\n", encoding="utf-8")
    prompt = prompts_mod.build_system_prompt(
        brand={"brand_name": "Miyori Studio", "agent_name_ru": "Miyori", "agent_name_en": "Miyori"},
        workspace=tmp_path,
        agents_md=agents_md,
        agents_md_max_chars=4000,
        tone_presets={"balanced": ""},
        skills_block="Available skills:\n- skill-a: desc",
        memories=[{"scope": "global", "content": "Dynamic user memory item"}],
        account_profile="engineering",
    )
    idx_agents = prompt.index("Project context (AGENTS.md):")
    idx_skills = prompt.index("Available skills:")
    idx_mem = prompt.index("User memory (explicit facts enabled by the operator):")
    assert idx_agents < idx_skills < idx_mem

    m1 = store.add_memory("First memory", scope="global", owner="alice")
    time.sleep(0.02)
    m2 = store.add_memory("Second memory", scope="global", owner="alice")
    # Update m1 so updated(m1) > updated(m2), yet created(m1) < created(m2)
    store.update_memory(m1["id"], enabled=True, owner="alice")
    active = store.active_memories(owner="alice")
    assert [m["id"] for m in active[:2]] == [m1["id"], m2["id"]]


def test_session_delete_purges_ctx_index_and_90d_retention_preserves_messages_memories(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MIYORI_USER", "tester")
    monkeypatch.setenv("MIYORI_PASS", "test-pass")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))

    monkeypatch.setattr(store, "DB", tmp_path / "sessions.sqlite")
    store.close_thread_connections()
    from agent import app as agent_app
    monkeypatch.setattr(agent_app, "USER", "tester")
    monkeypatch.setattr(agent_app, "PASS", "test-pass")

    sid = store.new_session("qwen-test", owner="tester")
    store.append(sid, "user", "Important permanent message")
    mem = store.add_memory("Permanent memory fact", scope="global", owner="tester")
    ctx_index.index_text("alpha beta gamma " * 200, label="tool:test", session_id=sid, owner="tester")
    assert ctx_index.stats(session_id=sid, owner="tester")["sources"] == 1

    # Check journal_size_limit pragma
    with sqlite3.connect(store.DB) as con:
        store._apply_fast_pragmas(con)
        jsl = con.execute("PRAGMA journal_size_limit").fetchone()[0]
        assert int(jsl) == 67108864

    # Seed old (120d) & fresh (1d) service rows
    old_ts = time.time() - (120 * 86400)
    fresh_ts = time.time() - 86400
    store.save_compaction_snapshot(sid, "auto", "summary", 1000, 200, "old snap", [])
    store.save_compaction_snapshot(sid, "auto", "summary", 1000, 200, "fresh snap", [])
    t_old = store.create_turn("t_old", sid, owner="tester", model="qwen")
    store.update_turn("t_old", status="done", finished=old_ts)
    t_live = store.create_turn("t_live", sid, owner="tester", model="qwen")
    wf_old = workflows.create_workflow(owner="tester", session_id=sid, title="old wf", steps=[{"name": "s1"}])

    with sqlite3.connect(store.DB) as con:
        snaps = con.execute("select id from compaction_snapshots order by created asc").fetchall()
        con.execute("update compaction_snapshots set created=? where id=?", (old_ts, snaps[0][0]))
        con.execute("update compaction_snapshots set created=? where id=?", (fresh_ts, snaps[1][0]))
        con.execute("update turns set updated=?, finished=?, started=? where id=?", (old_ts, old_ts, old_ts, t_old["id"]))
        con.execute("update turns set started=?, updated=? where id=?", (old_ts, old_ts, t_live["id"]))
        con.execute("update workflows set status='completed', updated=?, created=? where id=?", (old_ts, old_ts, wf_old["id"]))
        con.commit()

    pruned = store.prune_old_records(retention_days=90)
    assert pruned["compaction_snapshots"] == 1
    assert pruned["turns"] == 1
    assert pruned["workflows"] == 1
    assert pruned["workflow_steps"] == 1
    # Messages, memories, and active 'working' turns are NEVER deleted by retention
    assert len(store.messages(sid)) == 1
    assert any(m["id"] == mem["id"] for m in store.list_memories(owner="tester"))
    assert store.get_turn(t_live["id"]) is not None

    # DELETE /api/sessions/{sid} purges ctx_index rows for that session
    client = TestClient(agent_app.app)
    rdel = client.delete(f"/api/sessions/{sid}", auth=("tester", "test-pass"), headers={"X-Miyori-Request": "1"})
    assert rdel.status_code == 200
    assert ctx_index.stats(session_id=sid, owner="tester")["sources"] == 0


def test_hub_bench_sqlite_retention_caps(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from hub import app as hub_app

    monkeypatch.setattr(hub_app, "DB", tmp_path / "bench.sqlite")
    hub_app._INITIALIZED_DBS.clear()

    # Seed 25 test runs for one (model, test) and verify store_tests prunes down to 20
    for i in range(25):
        hub_app.store_tests("m1", [{"id": "t_speed", "ok": True, "wall_s": 1.0, "detail": f"run-{i}"}])

    with sqlite3.connect(hub_app.DB) as con:
        cnt = con.execute("select count(*) from tests where model='m1' and test='t_speed'").fetchone()[0]
        assert cnt == 20


def test_mcp_sidecars_and_traceproxy_stage3_fixes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 1. extract_mcp_widgets depth cap prevents infinite/deep recursion
    deep = {"kind": "status", "status": "ok", "summary": "leaf"}
    wrapped: Any = deep
    for _ in range(8):
        wrapped = {"content": json.dumps(wrapped)}
    assert mcp_mod.extract_mcp_widgets(wrapped) == []
    shallow = {"content": json.dumps({"content": json.dumps(deep)})}
    assert len(mcp_mod.extract_mcp_widgets(shallow)) == 1

    _install_fake_mcp(monkeypatch)
    mcp_root = str(Path(__file__).resolve().parent.parent / "config" / "mcp")
    if mcp_root not in sys.path:
        sys.path.insert(0, mcp_root)

    # 2. media_srv._vision sends enable_thinking=False
    sys.modules.pop("miyori_mcp.media_srv", None)
    media_srv = importlib.import_module("miyori_mcp.media_srv")
    sent_payloads: list[dict[str, Any]] = []

    class _FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, headers=None):
            sent_payloads.append(json or {})
            return _FakeResp()

    monkeypatch.setattr(media_srv.httpx, "Client", _FakeClient)
    assert media_srv._vision([(b"img", "image/png")], "describe") == "ok"
    assert sent_payloads[0].get("chat_template_kwargs") == {"enable_thinking": False}

    # 3. traceproxy: clears dead _registry on force=True, propagates non-200 status on stream, emits [DONE] on EOF
    monkeypatch.setattr(aggregator, "UPSTREAMS", [{"base": "http://127.0.0.1:19991", "token": ""}])
    monkeypatch.setattr(aggregator, "_registry", {"stale-model": {"base": "http://127.0.0.1:19991", "token": ""}})
    monkeypatch.setattr(aggregator, "_last_refresh_attempt_at", 0.0)

    class _DeadClient:
        is_closed = False

        async def get(self, *a, **kw):
            raise aggregator.httpx.ConnectError("down")

        async def aclose(self):
            pass

    monkeypatch.setattr(aggregator, "_shared_client", lambda trust_env: (_DeadClient(), False))
    reg_after = asyncio.run(aggregator.refresh_registry(force=True))
    assert reg_after == {}

    # Streaming non-200 returns real HTTP status code instead of HTTP 200 SSE
    monkeypatch.setattr(aggregator, "_registry", {"m-live": {"base": "http://127.0.0.1:19992", "token": ""}})
    monkeypatch.setattr(aggregator, "_registry_at", time.monotonic())

    class _ErrStreamResp:
        status_code = 429

        async def aread(self):
            return b'{"error":{"message":"rate limited"}}'

        async def aclose(self):
            pass

    class _EofStreamResp:
        status_code = 200

        async def aiter_lines(self):
            yield 'data: {"choices":[{"index":0,"delta":{"content":"hi"}}]}'

        async def aclose(self):
            pass

    mode = {"val": "err"}

    class _StreamCli:
        is_closed = False

        def build_request(self, method, url, **kw):
            return (method, url, kw)

        async def send(self, req, stream=False):
            return _ErrStreamResp() if mode["val"] == "err" else _EofStreamResp()

        async def aclose(self):
            pass

    monkeypatch.setattr(aggregator, "_shared_client", lambda trust_env: (_StreamCli(), False))
    client = TestClient(aggregator.app)
    r_err = client.post("/v1/chat/completions", json={"model": "m-live", "stream": True, "messages": []})
    assert r_err.status_code == 429
    assert "rate limited" in r_err.text

    mode["val"] = "eof"
    r_eof = client.post("/v1/chat/completions", json={"model": "m-live", "stream": True, "messages": []})
    assert r_eof.status_code == 200
    assert "data: [DONE]" in r_eof.text
