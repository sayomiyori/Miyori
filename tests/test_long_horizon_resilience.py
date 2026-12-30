"""Tests for T-2.4 Long-Horizon Session Resilience:
- Pair-safe store.history(limit=200 default) stripping leading orphaned tool messages
- External SQLite session_state + GET /api/sessions/{sid}/state + cleanup on drop()
- Persistent Tier 1 observation masking in SQLite
- usage.prompt_tokens calibration for auto-compaction
- api: external model auto-compaction using api_ctx_max
- Tier 3 pinned constraints surviving repeated compactions while messages[0] stays intact
- Tier 4 reactive fallback on HTTP 413 / context overflow errors
- Effort-linked step budget (max_steps_override=0 -> effort profile), soft warning at max_steps-2,
  and structured step_limit error event with can_continue=True.
"""
from __future__ import annotations

import asyncio
import importlib

import httpx
from fastapi.testclient import TestClient


def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_USER", "tester")
    monkeypatch.setenv("MIYORI_PASS", "test-pass")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_AUTO_COMPACT", "1")
    monkeypatch.setenv("MIYORI_AUTO_COMPACT_THRESHOLD", "0.80")
    monkeypatch.setenv("MIYORI_AUTO_COMPACT_KEEP_TAIL", "2")
    monkeypatch.setenv("MIYORI_MASK_TOOL_MIN_CHARS", "300")

    from agent import app as agent_app, core, providers, store
    importlib.reload(store)
    importlib.reload(providers)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return TestClient(agent_app.app), core, store, providers


class _StubRegistry:
    def __init__(self, max_ctx: int):
        self.max_ctx = max_ctx

    def model_for_role(self, role: str) -> str:
        return "qwen-test"

    def base_for(self, name: str) -> str:
        return "http://127.0.0.1:9999"

    def token_for(self, name: str) -> str:
        return ""

    def online(self, name: str) -> bool:
        return True

    def profiles(self):
        return {"qwen-test": {"backend": "external"}}

    def context_limits(self, name: str) -> dict:
        return {"default": self.max_ctx, "max": self.max_ctx}

    class RegistryError(Exception):
        pass


def test_history_default_limit_200_and_strips_leading_orphan_tool(monkeypatch, tmp_path):
    _, _, store, _ = _setup(monkeypatch, tmp_path)
    sid = store.new_session("qwen-test")
    # Write 50 user+assistant pairs = 100 messages (would be truncated by old limit=40)
    for i in range(50):
        store.append(sid, "user", f"u{i}")
        store.append(sid, "assistant", f"a{i}")
    full = store.history(sid)
    assert len(full) == 100
    assert full[0]["content"] == "u0"

    # Explicit tight slice that lands on a tool message must drop the leading orphan tool
    sid2 = store.new_session("qwen-test")
    store.append(sid2, "user", "first")
    store.append(sid2, "assistant", "", {"tool_calls": [{"id": "c1", "type": "function", "function": {"name": "grep", "arguments": "{}"}}]})
    store.append(sid2, "tool", "orphan-candidate", {"tool_call_id": "c1", "name": "grep"})
    store.append(sid2, "assistant", "after tool")
    sliced = store.history(sid2, limit=2)
    assert len(sliced) == 1
    assert sliced[0]["role"] == "assistant"


def test_session_state_crud_endpoint_and_drop_cleanup(monkeypatch, tmp_path):
    client, _, store, _ = _setup(monkeypatch, tmp_path)
    sid = store.new_session("qwen-test", owner="tester")
    st = store.upsert_session_state(
        sid,
        goal="Migrate billing module",
        constraints=["Do not touch legacy/"],
        touched_files=["a.py"],
        increment_compactions=True,
    )
    assert st["goal"] == "Migrate billing module"
    assert st["compaction_count"] == 1
    # Existing non-empty goal is preserved; lists merge & deduplicate
    st2 = store.upsert_session_state(
        sid,
        goal="Ignored overwrite",
        constraints=["do not touch legacy/", "Keep API v1"],
        touched_files=["b.py"],
    )
    assert st2["goal"] == "Migrate billing module"
    assert len(st2["constraints"]) == 2
    assert st2["touched_files"] == ["a.py", "b.py"]

    auth = ("tester", "test-pass")
    res = client.get(f"/api/sessions/{sid}/state", auth=auth, headers={"X-Miyori-Request": "1"})
    assert res.status_code == 200
    assert res.json()["state"]["goal"] == "Migrate billing module"

    # Non-owner cannot read state
    res_other = client.get(f"/api/sessions/{sid}/state", auth=("other", "pass"), headers={"X-Miyori-Request": "1"})
    assert res_other.status_code in (401, 404)

    assert store.drop(sid, owner="tester") is True
    assert store.get_session_state(sid) is None


def test_tier1_masking_persists_in_sqlite_across_turns(monkeypatch, tmp_path):
    _, core, store, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core.tools, "schemas", lambda: [])
    monkeypatch.setattr(core, "model_registry", _StubRegistry(1850))

    sid = store.new_session("qwen-test")
    store.append(sid, "user", "Inspect alpha")
    store.append(sid, "assistant", "", {"tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]})
    store.append(sid, "tool", "Y" * 4000, {"tool_call_id": "c1", "name": "read_file"})
    store.append(sid, "assistant", "Done alpha")
    store.append(sid, "user", "Next")
    store.append(sid, "assistant", "Ready")

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        return "Continued.", "", [], {"prompt_tokens": 300, "completion_tokens": 8}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)
    events = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Go", emit, model="qwen-test"))
    assert any(e["type"] == "compacted" and e["tier"] == "mask" for e in events)

    # Verify SQLite row itself is now masked so next turn loads the compact stub
    hist = store.history(sid)
    tool_msgs = [m for m in hist if m["role"] == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["content"].startswith("[Observation masked: tool=read_file")


def test_prompt_tokens_calibration_triggers_compaction_before_char_heuristic(monkeypatch, tmp_path):
    _, core, store, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core.tools, "schemas", lambda: [])
    # 5000 token window -> 80% trigger = 4000 tokens
    monkeypatch.setattr(core, "model_registry", _StubRegistry(5000))

    sid = store.new_session("qwen-test")
    monkeypatch.setattr(core.tools, "call", lambda name, args: {"ok": True, "out": "small"})

    step_idx = 0

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        nonlocal step_idx
        if "5 exact markdown sections" in str(messages[0].get("content", "")):
            return "## Goal & Constraints\nKeep rule X.\n## Active Work & Next Steps\nDone.", "", [], {}
        step_idx += 1
        if step_idx <= 2:
            # Char estimate is tiny (~400 tok), but engine reports 4500 real prompt_tokens!
            return "", "", [{"id": f"c{step_idx}", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}], {"prompt_tokens": 4500, "completion_tokens": 10}
        return "Finished after calibrated compact.", "", [], {"prompt_tokens": 900, "completion_tokens": 10}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)
    events = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Run calibrated", emit, model="qwen-test"))
    assert any(e["type"] == "compacted" for e in events)
    assert any(e["type"] == "done" and e["text"] == "Finished after calibrated compact." for e in events)


def test_api_external_model_supports_auto_compaction(monkeypatch, tmp_path):
    _, core, store, providers = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core.tools, "schemas", lambda: [])
    monkeypatch.setattr(core, "model_registry", None)
    monkeypatch.setattr(
        providers,
        "resolve_model",
        lambda name: {
            "base": "https://api.example.test/v1",
            "remote_model": "gpt-test",
            "api_key": "sk-test",
            "protocol": "openai",
            "context_max": 1850,
        },
    )

    sid = store.new_session("api:test/gpt-test")
    store.append(sid, "user", "Check")
    store.append(sid, "assistant", "", {"tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]})
    store.append(sid, "tool", "A" * 4200, {"tool_call_id": "c1", "name": "read_file"})
    store.append(sid, "assistant", "Ok")

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        return "API compacted ok.", "", [], {"prompt_tokens": 400, "completion_tokens": 8}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)
    events = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Continue", emit, model="api:test/gpt-test"))
    assert any(e["type"] == "compacted" and e["tier"] == "mask" for e in events)
    assert any(e["type"] == "done" and e["text"] == "API compacted ok." for e in events)


def test_tier4_reactive_fallback_on_http_413_and_pinned_state(monkeypatch, tmp_path):
    _, core, store, _ = _setup(monkeypatch, tmp_path)
    # Large enough that proactive threshold doesn't fire before 413, small enough to test reactive
    monkeypatch.setattr(core, "model_registry", _StubRegistry(200_000))

    sid = store.new_session("qwen-test")
    store.upsert_session_state(sid, goal="Original Goal", constraints=["Never drop auth"])
    for i in range(4):
        store.append(sid, "user", f"Turn {i}: " + ("M" * 400))
        store.append(sid, "assistant", f"Ans {i}: " + ("N" * 400))

    calls = 0

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        nonlocal calls
        if "5 exact markdown sections" in str(messages[0].get("content", "")):
            assert "[Pinned Session State]" in messages[1]["content"]
            return "## Goal & Constraints\nNever drop auth.\n## Active Work & Next Steps\nResume.", "", [], {}
        calls += 1
        if calls == 1:
            raise RuntimeError("model HTTP 413: prompt is too long for context length")
        assert "[Pinned Session State]" in messages[1]["content"]
        assert "Never drop auth" in messages[1]["content"]
        assert messages[0]["role"] == "system"
        return "Recovered via reactive fallback.", "", [], {"prompt_tokens": 500, "completion_tokens": 10}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)
    events = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Keep going", emit, model="qwen-test"))
    comp = [e for e in events if e["type"] == "compacted"]
    assert len(comp) == 1
    assert comp[0]["mode"] == "reactive"
    assert comp[0]["tier"] == "reactive"
    assert any(e["type"] == "done" and e["text"] == "Recovered via reactive fallback." for e in events)

    # Uncompressible single message still fails loudly
    sid2 = store.new_session("qwen-test")

    async def always_413(messages, schema, base, name, token="", max_tokens=None):
        raise RuntimeError("model HTTP 413: prompt is too long")

    monkeypatch.setattr(core, "_chat_stream", always_413)
    events2 = []

    async def emit2(ev):
        events2.append(ev)

    asyncio.run(core.run_turn(sid2, "Tiny", emit2, model="qwen-test"))
    assert any(e["type"] == "error" and "413" in e["text"] for e in events2)


def test_effort_step_budget_soft_warning_and_continue_event(monkeypatch, tmp_path):
    _, core, store, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry(524288))
    assert core.EFFORT_PROFILES["low"]["max_steps"] == 48
    assert core.EFFORT_PROFILES["medium"]["max_steps"] == 64
    assert core.EFFORT_PROFILES["high"]["max_steps"] == 96
    assert core.EFFORT_PROFILES["max"]["max_steps"] == 160

    # Test max_steps_override=0 falls back to effort profile, and explicit override=4 triggers soft warning at step 3 (index 2)
    sid = store.new_session("qwen-test")
    monkeypatch.setattr(core.tools, "call", lambda name, args: {"ok": True})
    seen_notices = []
    step_counter = 0

    async def always_tool(messages, schema, base, name, token="", max_tokens=None):
        nonlocal step_counter
        step_counter += 1
        if any("[Step budget notice:" in str(m.get("content", "")) for m in messages):
            seen_notices.append(len(messages))
        return "", "", [{
            "id": f"tc_{step_counter}",
            "type": "function",
            "function": {"name": "list_dir", "arguments": f'{{"path": "dir_{step_counter}"}}'},
        }], {"prompt_tokens": 200, "completion_tokens": 5}

    monkeypatch.setattr(core, "_chat_stream", always_tool)
    events = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Loop", emit, model="qwen-test", max_steps_override=4))
    assert [(ev["step"], ev["step_limit"]) for ev in events if "step_limit" in ev] == [
        (step, 4) for step in range(1, 5)
    ]
    assert len(seen_notices) >= 1  # soft warning injected at max_steps - 2
    err_ev = [e for e in events if e["type"] == "error"][-1]
    assert err_ev["code"] == "step_limit"
    assert err_ev["can_continue"] is True
    assert err_ev["steps"] == 4

    # Verify max_steps_override=0 uses effort profile ("low" -> 48 steps)
    sid2 = store.new_session("qwen-test")
    events2 = []

    async def emit2(ev):
        events2.append(ev)

    asyncio.run(core.run_turn(sid2, "Loop auto", emit2, model="qwen-test", effort="low", max_steps_override=0))
    assert [(ev["step"], ev["step_limit"]) for ev in events2 if "step_limit" in ev] == [
        (step, 48) for step in range(1, 49)
    ]
    err_ev2 = [e for e in events2 if e["type"] == "error"][-1]
    assert err_ev2["steps"] == 48
    assert err_ev2["can_continue"] is True


def test_doom_loop_breaker_blocks_repeated_failing_tool_calls(monkeypatch, tmp_path):
    _, core, store, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry(524288))
    sid = store.new_session("qwen-test")

    exec_count = 0

    def failing_mcp_call(name, args):
        nonlocal exec_count
        exec_count += 1
        return {"ok": True, "content": '{"ok": false, "error": "HTTP 400", "entity": "Catalog_Номенклатура"}'}

    monkeypatch.setattr(core.tools, "call", failing_mcp_call)

    async def stubborn_model(messages, schema, base, name, token="", max_tokens=None):
        return "", "", [{
            "id": "tc_loop",
            "type": "function",
            "function": {"name": "list_dir", "arguments": '{"path": "."}'},
        }], {"prompt_tokens": 200, "completion_tokens": 5}

    monkeypatch.setattr(core, "_chat_stream", stubborn_model)
    events = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Repeat failing tool", emit, model="qwen-test", effort="medium", max_steps_override=0))
    # Executed twice (DOOM_LOOP_LIMIT - 1 = 2), then blocked 3 times -> aborted at step 5 (far below 48)
    assert exec_count == 2
    blocked_results = [
        e for e in events
        if e["type"] == "tool_result" and "doom_loop_blocked" in str((e.get("result") or {}).get("error", ""))
    ]
    assert len(blocked_results) == 3
    err_ev = [e for e in events if e["type"] == "error"][-1]
    assert err_ev["code"] == "doom_loop"
    assert err_ev["can_continue"] is True
    assert err_ev["steps"] < 10


def test_doom_loop_resets_after_distinct_mutation_but_catches_oscillation(monkeypatch, tmp_path):
    import json

    _, core, store, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry(524288))

    # 1) Edit-test-fix cycle with distinct write_file mutations resets doom-loop counters cleanly.
    sid_ok = store.new_session("qwen-test")
    shell_runs = 0
    seq_ok = [
        ("write_file", {"path": "app.py", "content": "v1"}),
        ("shell", {"cmd": "python3 -m unittest"}),
        ("write_file", {"path": "app.py", "content": "v2"}),
        ("shell", {"cmd": "python3 -m unittest"}),
        ("write_file", {"path": "app.py", "content": "v3"}),
        ("shell", {"cmd": "python3 -m unittest"}),
    ]
    idx_ok = [0]

    def call_ok(name, args):
        nonlocal shell_runs
        if name == "write_file":
            return {"ok": True, "path": args["path"], "bytes": len(args["content"])}
        shell_runs += 1
        if shell_runs < 3:
            return {"ok": False, "exit": 1, "stderr": f"fail {shell_runs}"}
        return {"ok": True, "exit": 0, "stdout": "OK"}

    async def model_ok(messages, schema, base, name, token="", max_tokens=None):
        if idx_ok[0] < len(seq_ok):
            tname, targs = seq_ok[idx_ok[0]]
            idx_ok[0] += 1
            return "", "", [{
                "id": f"tc_{idx_ok[0]}",
                "type": "function",
                "function": {"name": tname, "arguments": json.dumps(targs)},
            }], {"prompt_tokens": 100, "completion_tokens": 5}
        return "All tests pass", "", [], {"prompt_tokens": 100, "completion_tokens": 5}

    monkeypatch.setattr(core.tools, "call", call_ok)
    monkeypatch.setattr(core, "_chat_stream", model_ok)
    events_ok = []

    async def emit_ok(ev):
        events_ok.append(ev)

    asyncio.run(core.run_turn(sid_ok, "Fix tests", emit_ok, model="qwen-test", effort="low", max_steps_override=0))
    assert shell_runs == 3
    assert any(e["type"] == "done" and e["text"] == "All tests pass" for e in events_ok)
    assert not any("doom_loop_blocked" in str((e.get("result") or {}).get("error", "")) for e in events_ok if e["type"] == "tool_result")

    # 2) Repeating an already-seen write_file(v1) does NOT reset failing test counter -> aborts as doom_loop.
    sid_osc = store.new_session("qwen-test")
    seq_osc = [
        ("write_file", {"path": "app.py", "content": "v1"}),
        ("shell", {"cmd": "python3 -m unittest"}),
        ("write_file", {"path": "app.py", "content": "v1"}),
        ("shell", {"cmd": "python3 -m unittest"}),
    ]
    idx_osc = [0]

    def call_osc(name, args):
        if name == "write_file":
            return {"ok": True, "path": args["path"], "bytes": len(args["content"])}
        return {"ok": False, "exit": 1, "stderr": "still failing"}

    async def model_osc(messages, schema, base, name, token="", max_tokens=None):
        if idx_osc[0] < len(seq_osc):
            tname, targs = seq_osc[idx_osc[0]]
            idx_osc[0] += 1
            return "", "", [{
                "id": f"to_{idx_osc[0]}",
                "type": "function",
                "function": {"name": tname, "arguments": json.dumps(targs)},
            }], {"prompt_tokens": 100, "completion_tokens": 5}
        return "", "", [{
            "id": "to_rep",
            "type": "function",
            "function": {"name": "shell", "arguments": json.dumps({"cmd": "python3 -m unittest"})},
        }], {"prompt_tokens": 100, "completion_tokens": 5}

    monkeypatch.setattr(core.tools, "call", call_osc)
    monkeypatch.setattr(core, "_chat_stream", model_osc)
    events_osc = []

    async def emit_osc(ev):
        events_osc.append(ev)

    asyncio.run(core.run_turn(sid_osc, "Oscillate", emit_osc, model="qwen-test", effort="low", max_steps_override=0))
    err_osc = [e for e in events_osc if e["type"] == "error"][-1]
    assert err_osc["code"] == "doom_loop"
    assert err_osc["can_continue"] is True
