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


def test_round1_schema_calibration_cyrillic_summarize_redaction_and_source_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(store, "DB", tmp_path / "sessions.sqlite")
    store.close_thread_connections()

    # 1. No double-counting of schema in last_est_tokens during multi-step _run_turn_inner
    sid = store.new_session("qwen-test")
    big_schema = [
        {"type": "function", "function": {"name": f"fake_t{i}", "description": "X" * 400, "parameters": {"type": "object"}}}
        for i in range(6)
    ]
    observed_eff_tokens: list[int] = []
    orig_auto_compact = core._auto_compress_if_needed

    async def _spy_auto_compact(*args, **kwargs):
        if kwargs.get("effective_tokens") is not None:
            observed_eff_tokens.append(int(kwargs["effective_tokens"]))
        return args[1]

    step_counter = [0]

    async def _fake_turn_stream(msgs, schema, base, model_name, token, max_tokens=None, **kw):
        step_counter[0] += 1
        if step_counter[0] == 1:
            return (
                "",
                "",
                [{"id": "c1", "type": "function", "function": {"name": "fake_t0", "arguments": "{}"}}],
                {"prompt_tokens": 5000, "completion_tokens": 10},
            )
        return "done", "", [], {"prompt_tokens": 5050, "completion_tokens": 5}

    monkeypatch.setattr(core, "_auto_compress_if_needed", _spy_auto_compact)
    monkeypatch.setattr(core, "_chat_stream", _fake_turn_stream)
    monkeypatch.setattr(core, "endpoint_info", lambda m: ("http://127.0.0.1:9999", "qwen-test", "", "openai", 32768))
    monkeypatch.setattr(core.tools, "schemas", lambda: big_schema)
    monkeypatch.setattr(core.tools, "call", lambda name, args: {"ok": True})

    async def _noop_emit(ev: dict[str, Any]):
        pass

    asyncio.run(core.run_turn(sid, "hello", _noop_emit, model="qwen-test", auto_compact=True))
    assert len(observed_eff_tokens) >= 2
    schema_toks = core.estimate_tokens([], schema=big_schema) - core.estimate_tokens([])
    # Step 2 effective_tokens must stay close to engine prompt_tokens (5000 + small tool delta), never +schema_toks
    assert observed_eff_tokens[1] >= 5000
    assert observed_eff_tokens[1] < 5000 + schema_toks // 2

    monkeypatch.setattr(core, "_auto_compress_if_needed", orig_auto_compact)

    # 2. _summarize_older budgets Cyrillic input by _estimate_text_tokens, not ASCII char count
    captured_payloads: list[str] = []

    async def _capture_sum(prompt_msgs, schema, base, name, token="", max_tokens=None):
        captured_payloads.append(str(prompt_msgs[1]["content"]))
        return "## Goal & Constraints\nOk", "", [], {}

    monkeypatch.setattr(core, "_chat_stream", _capture_sum)
    cyr_older = [{"role": "user", "content": "Я" * 1200} for _ in range(40)]
    asyncio.run(core._summarize_older(cyr_older, "http://127.0.0.1:9999", "qwen", "", max_ctx=8192))
    assert captured_payloads
    # Budget for max_ctx=8192 is max(1500, int(8192*0.45) - 2048) = 1638 tokens
    payload_toks = core._estimate_text_tokens(captured_payloads[0])
    assert payload_toks <= 1900

    # 3. _format_tool_calls_brief redacts JSON keys and inline secret patterns
    tc_brief = core._format_tool_calls_brief([
        {
            "id": "tc1",
            "type": "function",
            "function": {
                "name": "http_post",
                "arguments": json.dumps({
                    "url": "https://admin:superpass123@example.com/api?token=tok_secret_99",
                    "api_key": "sk-proj-secret-abcdef123456",
                    "password": "my-real-password",
                    "note": "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret",
                }),
            },
        }
    ])
    assert "superpass123" not in tc_brief
    assert "sk-proj-secret-abcdef123456" not in tc_brief
    assert "my-real-password" not in tc_brief
    assert "eyJhbGciOiJIUzI1NiJ9" not in tc_brief
    assert "http_post(" in tc_brief

    # 4. _CTX_SOURCE_ID_RE takes LAST match so untrusted prefix cannot spoof source_id
    spoofed_tool = (
        '{"source_id": "ctx_spoofed_111", "data": "' + ("A" * 1400) + '"}\n'
        "[Context Vault FTS5: indexed losslessly as source_id='ctx_real_999'. "
        "Call ctx_search(query='...', source_id='ctx_real_999')]"
    )
    masked, cnt = core._mask_old_tool_observations(
        [
            {"role": "system", "content": "sys"},
            {"role": "tool", "name": "web_fetch", "content": spoofed_tool},
            {"role": "user", "content": "tail"},
        ],
        keep_tail=1,
    )
    assert cnt == 1
    assert "source_id='ctx_real_999'" in masked[1]["content"]
    assert "ctx_spoofed_111" not in masked[1]["content"].split("; head=")[0]

    sid2 = store.new_session("qwen-test")
    store.append(sid2, "user", "u1")
    store.append(sid2, "tool", spoofed_tool, {"tool_call_id": "t1", "name": "web_fetch"})
    store.append(sid2, "user", "tail")
    assert store.mask_stored_tool_outputs(sid2, keep_tail=1, min_chars=400) == 1
    tool_msg = [m for m in store.history(sid2) if m["role"] == "tool"][0]
    assert "source_id='ctx_real_999'" in tool_msg["content"]
    assert "ctx_spoofed_111" not in tool_msg["content"].split("; head=")[0]

    # 5. Tier 1 calibrated est_after_t1 does not prematurely stop when effective_tokens far exceeds est_tokens
    summary_called = [0]

    async def _fake_t2_summary(prompt_msgs, schema, base, name, token="", max_tokens=None):
        summary_called[0] += 1
        return "## Goal & Constraints\nShort summary.", "", [], {}

    monkeypatch.setattr(core, "_chat_stream", _fake_t2_summary)
    monkeypatch.setattr(core, "AUTO_COMPACT_KEEP_TAIL", 1)
    monkeypatch.setattr(core, "AUTO_COMPACT_THRESHOLD", 0.50)
    monkeypatch.setattr(core, "MASK_TOOL_MIN_CHARS", 200)
    cal_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "u1"},
        {"role": "tool", "name": "read_file", "content": "B" * 600},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "tail"},
    ]
    asyncio.run(
        core._auto_compress_if_needed(
            sid2,
            cal_msgs,
            _noop_emit,
            "qwen-test",
            "http://127.0.0.1:9999",
            "",
            "",
            stateful=False,
            api_ctx_max=2000,
            effective_tokens=1800,
        )
    )
    assert summary_called[0] == 1

    # 6. extract_mcp_widgets handles deeply nested JSON RecursionError without raising
    deep_json = "[" * 5000 + "]" * 5000
    assert mcp_mod.extract_mcp_widgets(deep_json) == []


def test_round1_active_memories_newest_40_and_prune_preserves_cancelled_and_1000_workflows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(store, "DB", tmp_path / "sessions.sqlite")
    store.close_thread_connections()

    # 1. Insert 45 memories with explicit increasing created timestamps
    created_ids: list[str] = []
    base_ts = 1_700_000_000.0
    for i in range(45):
        m = store.add_memory(f"Memory fact #{i:02d}", scope="global", owner="bob")
        created_ids.append(m["id"])
    with sqlite3.connect(store.DB) as con:
        for i, mid in enumerate(created_ids):
            con.execute("update memories set created=?, updated=? where id=?", (base_ts + i, base_ts + i, mid))
        con.commit()

    active = store.active_memories(owner="bob")
    assert len(active) == 40
    # Must contain the 40 NEWEST memories (indices 5..44) sorted in ascending created order (5..44)
    assert [m["id"] for m in active] == created_ids[5:]

    # 2. prune_old_records preserves cancelled/interrupted turns while session still has messages
    old_ts = time.time() - (120 * 86400)
    sid_with_msgs = store.new_session("qwen-test", owner="bob")
    store.append(sid_with_msgs, "user", "Stopped EIS task")
    sid_empty = store.new_session("qwen-test", owner="bob")

    store.create_turn("t_cancel_keep", sid_with_msgs, owner="bob", model="qwen")
    store.update_turn("t_cancel_keep", status="cancelled", finished=old_ts)
    store.create_turn("t_interrupt_keep", sid_with_msgs, owner="bob", model="qwen")
    store.update_turn("t_interrupt_keep", status="interrupted", finished=old_ts)
    store.create_turn("t_done_prune", sid_with_msgs, owner="bob", model="qwen")
    store.update_turn("t_done_prune", status="completed", finished=old_ts)
    store.create_turn("t_cancel_empty_prune", sid_empty, owner="bob", model="qwen")
    store.update_turn("t_cancel_empty_prune", status="cancelled", finished=old_ts)

    # Seed over 1000 expired workflows and steps to ensure SQL subquery avoids SQLITE_MAX_VARIABLE_NUMBER
    workflows.create_workflow(owner="bob", session_id=sid_with_msgs, title="seed", steps=[{"name": "s0"}])
    with sqlite3.connect(store.DB) as con:
        con.execute("update turns set started=?, updated=?, finished=?", (old_ts, old_ts, old_ts))
        con.execute("delete from workflow_steps")
        con.execute("delete from workflows")
        wf_rows = [
            (f"wf_{i:04d}", "bob", sid_with_msgs, f"WF {i}", "completed", old_ts, old_ts)
            for i in range(1050)
        ]
        step_rows = [
            (f"ws_{i:04d}", f"wf_{i:04d}", 0, "step", "done")
            for i in range(1050)
        ]
        con.executemany(
            "insert into workflows(id, owner, session_id, title, status, created, updated) values(?,?,?,?,?,?,?)",
            wf_rows,
        )
        con.executemany(
            "insert into workflow_steps(id, workflow_id, step_idx, name, status) values(?,?,?,?,?)",
            step_rows,
        )
        con.commit()

    pruned = store.prune_old_records(retention_days=90)
    assert pruned["turns"] == 2
    assert pruned["workflows"] == 1050
    assert pruned["workflow_steps"] == 1050
    assert store.get_turn("t_cancel_keep") is not None
    assert store.get_turn("t_interrupt_keep") is not None
    assert store.get_turn("t_done_prune") is None
    assert store.get_turn("t_cancel_empty_prune") is None


def test_round1_drop_all_sessions_preserves_account_wide_ctx_docs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MIYORI_USER", "tester")
    monkeypatch.setenv("MIYORI_PASS", "test-pass")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))

    monkeypatch.setattr(store, "DB", tmp_path / "sessions.sqlite")
    store.close_thread_connections()
    ctx_index.close_thread_connections()
    from agent import app as agent_app
    monkeypatch.setattr(agent_app, "USER", "tester")
    monkeypatch.setattr(agent_app, "PASS", "test-pass")

    s1 = store.new_session("qwen-test", owner="tester")
    s2 = store.new_session("qwen-test", owner="tester")
    ctx_index.index_text("session one doc content", label="s1", session_id=s1, owner="tester")
    ctx_index.index_text("session two doc content", label="s2", session_id=s2, owner="tester")
    ctx_index.index_text("account wide manual content", label="acct", session_id="", owner="tester")

    assert ctx_index.purge_sessions(["", "   "], owner="tester") == 0

    client = TestClient(agent_app.app)
    resp = client.delete(
        "/api/sessions?confirm=1",
        auth=("tester", "test-pass"),
        headers={"X-Miyori-Request": "1"},
    )
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 2
    assert ctx_index.stats(session_id=s1, owner="tester")["sources"] == 1
    # Only the account-wide session_id='' doc remains
    with sqlite3.connect(store.DB) as con:
        rows = con.execute("select session_id, label from ctx_sources where owner='tester'").fetchall()
    assert rows == [("", "acct")]


def test_round1_docs_srv_ocr_cap_before_parser_and_auto_preserves_text_pdf(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_mcp(monkeypatch)
    mcp_root = str(Path(__file__).resolve().parent.parent / "config" / "mcp")
    if mcp_root not in sys.path:
        sys.path.insert(0, mcp_root)
    monkeypatch.setenv("DOCS_OCR_MAX_PAGES", "2")
    monkeypatch.setenv("DOCS_ROOTS", str(tmp_path))

    sys.modules.pop("miyori_mcp.docs_srv", None)
    docs_srv = importlib.import_module("miyori_mcp.docs_srv")

    sample_pdf = tmp_path / "sample.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    # 1. Under ocr="force", eff_end is capped BEFORE _call_parser_service and notice is appended
    parser_calls: list[tuple[int, int, str]] = []

    def _fake_parser(target, pstart, pend, ocr):
        parser_calls.append((pstart, pend, ocr))
        return "\n\n".join(f"--- Page {p} ---\nOCR text {p}" for p in range(pstart, pend + 1))

    monkeypatch.setattr(docs_srv, "_call_parser_service", _fake_parser)
    forced_out = docs_srv.doc_parse(str(sample_pdf), page_start=1, page_end=10, ocr="force")
    assert parser_calls == [(1, 2, "force")]
    assert "OCR page cap reached" in forced_out
    assert "page_start=3" in forced_out

    # 2. Local pypdf under ocr="auto": plain text-layer PDF is NOT truncated and runs 0 OCR calls
    monkeypatch.setattr(docs_srv, "_call_parser_service", lambda *a, **kw: None)
    ocr_calls: list[int] = []
    monkeypatch.setattr(docs_srv, "_ocr_bytes", lambda blob, mime, pno: (ocr_calls.append(pno) or f"ocr-{pno}", "vision-ocr"))

    class _FakeImg:
        data = b"PNG"

    class _FakePage:
        def __init__(self, text: str, has_img: bool = False):
            self._text = text
            self.images = [_FakeImg()] if has_img else []

        def extract_text(self) -> str:
            return self._text

    pages_box: list[Any] = [
        _FakePage(f"Plain text layer content on page {i} with plenty of characters to exceed forty.")
        for i in range(1, 6)
    ]

    fake_pypdf = types.ModuleType("pypdf")
    fake_pypdf.PdfReader = lambda _p: types.SimpleNamespace(pages=pages_box)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pypdf", fake_pypdf)

    auto_text_out = docs_srv.doc_parse(str(sample_pdf), page_start=1, page_end=0, ocr="auto")
    assert ocr_calls == []
    assert "--- Page 5 ---" in auto_text_out
    assert "OCR page cap reached" not in auto_text_out

    # 3. Local pypdf under ocr="auto" with 4 scanned pages caps OCR at 2 pages while keeping all pages
    pages_box[:] = [_FakePage(f"p{i}", has_img=True) for i in range(1, 5)]
    auto_scan_out = docs_srv.doc_parse(str(sample_pdf), page_start=1, page_end=0, ocr="auto")
    assert ocr_calls == [1, 2]
    assert "--- Page 4 ---" in auto_scan_out
    assert "OCR page cap reached" in auto_scan_out
    assert "page_start=3" in auto_scan_out


def test_round1_shell_srv_ssh_run_drain_and_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_mcp(monkeypatch)
    mcp_root = str(Path(__file__).resolve().parent.parent / "config" / "mcp")
    if mcp_root not in sys.path:
        sys.path.insert(0, mcp_root)
    monkeypatch.setenv("SSH_MODE", "allow")
    monkeypatch.setenv("SSH_ALLOW", r"^echo(\s+.*)?$")
    monkeypatch.setenv("SSH_TARGETS", json.dumps({"box": {"host": "127.0.0.1", "user": "dev"}}))

    sys.modules.pop("miyori_mcp.shell_srv", None)
    shell_srv = importlib.import_module("miyori_mcp.shell_srv")
    monkeypatch.setattr(shell_srv, "SSH_MAX_OUTPUT", 1024)

    class _ChunkStream:
        def __init__(self, chunks: list[bytes], channel: Any):
            self._chunks = list(chunks)
            self.channel = channel
            self.drained = False

        def read(self, n: int = 4096) -> bytes:
            if not self._chunks:
                self.drained = True
                return b""
            return self._chunks.pop(0)

    class _FakeChan:
        def __init__(self, ready: bool = True):
            self.ready = ready
            self.closed = False
            self.timeout = None

        def settimeout(self, t: float) -> None:
            self.timeout = t

        def exit_status_ready(self) -> bool:
            return self.ready

        def recv_exit_status(self) -> int:
            return 0

        def close(self) -> None:
            self.closed = True

    state: dict[str, Any] = {}

    class _FakeSSHClient:
        def load_system_host_keys(self):
            pass

        def set_missing_host_key_policy(self, p):
            pass

        def connect(self, **kw):
            pass

        def exec_command(self, cmd, timeout=None):
            stdin = types.SimpleNamespace(close=lambda: None)
            return stdin, state["out"], state["err"]

        def close(self):
            pass

    fake_paramiko = types.ModuleType("paramiko")
    fake_paramiko.SSHClient = _FakeSSHClient  # type: ignore[attr-defined]
    fake_paramiko.RejectPolicy = lambda: object()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "paramiko", fake_paramiko)

    # Case 1: Overflow beyond read_cap (4096) drains completely without stalling
    ch1 = _FakeChan(ready=True)
    state["out"] = _ChunkStream([b"A" * 3000, b"B" * 3000, b"C" * 3000], ch1)
    state["err"] = _ChunkStream([b"E" * 100], ch1)
    raw_ok = shell_srv.ssh_run("box", "echo big", timeout=5)
    assert '"ok": true' in raw_ok
    assert '"exit": 0' in raw_ok
    assert state["out"].drained is True
    assert state["err"].drained is True

    # Case 2: Never-ready exit status hits deadline and closes channel instead of hanging
    ch2 = _FakeChan(ready=False)
    state["out"] = _ChunkStream([], ch2)
    state["err"] = _ChunkStream([], ch2)
    t0 = time.monotonic()
    res_to = json.loads(shell_srv.ssh_run("box", "echo hang", timeout=1))
    elapsed = time.monotonic() - t0
    assert res_to["ok"] is False
    assert "timed out" in res_to["error"]
    assert ch2.closed is True
    assert elapsed < 3.0


def test_round1_traceproxy_cooldown_after_gather_and_streaming_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Slow gather sets _last_refresh_attempt_at AFTER gather completes
    monkeypatch.setattr(aggregator, "UPSTREAMS", [{"base": "http://127.0.0.1:19993", "token": ""}])
    monkeypatch.setattr(aggregator, "_registry", {})
    monkeypatch.setattr(aggregator, "_registry_at", 0.0)
    monkeypatch.setattr(aggregator, "_last_refresh_attempt_at", 0.0)
    monkeypatch.setattr(aggregator, "_REFRESH_COOLDOWN_S", 0.5)

    probe_calls = [0]

    class _SlowDeadClient:
        is_closed = False

        async def get(self, *a, **kw):
            probe_calls[0] += 1
            await asyncio.sleep(0.15)
            raise aggregator.httpx.ConnectError("slow dead")

        async def aclose(self):
            pass

    monkeypatch.setattr(aggregator, "_shared_client", lambda trust_env: (_SlowDeadClient(), False))

    async def _run_cooldown():
        await aggregator.refresh_registry(force=True)
        # Immediately after slow gather, second call must hit cooldown and skip probing
        await aggregator.refresh_registry(force=True)

    asyncio.run(_run_cooldown())
    assert probe_calls[0] == 1

    # 2. Streaming chat closes owned client on CancelledError during send AND closes resp+cli on mid-stream cancel
    monkeypatch.setattr(aggregator, "_registry", {"m-cancel": {"base": "http://127.0.0.1:19994", "token": ""}})
    monkeypatch.setattr(aggregator, "_registry_at", time.monotonic())

    events = {"cli_closed": 0, "resp_closed": 0}

    class _CancelSendCli:
        is_closed = False

        def build_request(self, method, url, **kw):
            return (method, url)

        async def send(self, req, stream=False):
            raise asyncio.CancelledError()

        async def aclose(self):
            events["cli_closed"] += 1

    monkeypatch.setattr(aggregator, "_shared_client", lambda trust_env: (_CancelSendCli(), True))

    class _FakeRequest:
        headers: dict[str, str] = {}

        async def stream(self):
            yield json.dumps({"model": "m-cancel", "stream": True, "messages": []}).encode()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(aggregator.chat(_FakeRequest()))  # type: ignore[arg-type]
    assert events["cli_closed"] == 1

    # Mid-stream cancellation closes both resp and owned client
    events["cli_closed"] = 0
    events["resp_closed"] = 0

    class _MidCancelResp:
        status_code = 200

        async def aiter_lines(self):
            yield 'data: {"choices":[{"index":0,"delta":{"content":"part1"}}]}'
            raise asyncio.CancelledError()

        async def aclose(self):
            events["resp_closed"] += 1

    class _MidCancelCli:
        is_closed = False

        def build_request(self, method, url, **kw):
            return (method, url)

        async def send(self, req, stream=False):
            return _MidCancelResp()

        async def aclose(self):
            events["cli_closed"] += 1

    monkeypatch.setattr(aggregator, "_shared_client", lambda trust_env: (_MidCancelCli(), True))

    async def _run_mid_cancel():
        sresp = await aggregator.chat(_FakeRequest())  # type: ignore[arg-type]
        agen = sresp.body_iterator
        chunk = await agen.__anext__()
        assert b"part1" in chunk
        with pytest.raises(asyncio.CancelledError):
            await agen.__anext__()

    asyncio.run(_run_mid_cancel())
    assert events["resp_closed"] == 1
    assert events["cli_closed"] == 1
