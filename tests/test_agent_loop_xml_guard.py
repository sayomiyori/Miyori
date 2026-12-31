"""Tests for XML tool-call leak guard, full-file rewrite / failing-shell anti-loop,
inline-code prompt rule, and step_limit final wrap-up summary.
"""
from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path

import pytest


def _setup(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    import agent.core as core
    import agent.prompts as prompts
    import agent.store as store
    import agent.tools as tools

    importlib.reload(store)
    importlib.reload(tools)
    importlib.reload(prompts)
    importlib.reload(core)
    return core, store, tools, prompts


class _StubRegistry:
    RegistryError = RuntimeError

    def __init__(self, ctx: int = 524288) -> None:
        self._ctx = ctx

    def online(self, _name: str) -> bool:
        return True

    def profiles(self) -> dict:
        return {}

    def base_for(self, _name: str) -> str:
        return "http://127.0.0.1:8003"

    def token_for(self, _name: str) -> str:
        return ""

    def context_for(self, _name: str) -> int:
        return self._ctx

    def context_limits(self, _name: str) -> dict:
        return {"default": self._ctx, "max": self._ctx}

    def running(self) -> dict:
        return {}


def test_detect_leaked_tool_xml_blocks_corrupted_payloads_including_real_edit_file_and_crlf(
    monkeypatch, tmp_path: Path
) -> None:
    core, store, tools, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())

    # 1. Pure helper edge cases: write_file, real edit_file (old/new), shell, mcp__shell__, device_exec, CRLF & glued tags
    assert core._detect_leaked_tool_xml("write_file", {"path": "a.py", "content": "print(1)\n</parameter>\n<parameter=path>\na.py"}) is not None
    assert core._detect_leaked_tool_xml("write_file", {"path": "a.py", "content": "print(1)\r\n</parameter>\r\n"}) is not None
    assert core._detect_leaked_tool_xml("write_file", {"path": "a.py", "content": "print(1)\n</parameter></function>\n"}) is not None
    # Real tools.edit_file uses `old` and `new`
    assert core._detect_leaked_tool_xml("edit_file", {"path": "a.py", "old": "</parameter>", "new": ""}) is None
    assert core._detect_leaked_tool_xml("edit_file", {"path": "a.py", "old": "x", "new": "y\n</parameter>\n"}) is not None
    assert core._detect_leaked_tool_xml("shell", {"cmd": "cat > a.py << 'EOF'\nprint(1)\n</parameter>\nEOF"}) is not None
    assert core._detect_leaked_tool_xml("mcp__shell__run", {"command": "echo hi\n</parameter>\n"}) is not None
    assert core._detect_leaked_tool_xml("device_exec", {"action": "write_file", "params": {"path": "a.py", "content": "x\n</parameter>\n"}}) is not None
    assert core._detect_leaked_tool_xml("device_exec", {"action": "run_shell", "params": {"command": "echo 1\n</function>\n"}}) is not None
    # Legitimate sed cleanup and Python string literals must NOT be rejected
    assert core._detect_leaked_tool_xml("shell", {"cmd": "sed -i '/^<\\/parameter>$/d' btree_lru.py"}) is None
    assert core._detect_leaked_tool_xml("write_file", {"path": "test.py", "content": 'assert "</parameter>" in err\n'}) is None

    # 2. End-to-end with real tools.edit_file: leaked `new` must NOT modify the file on disk
    target = tmp_path / "ws" / "real_edit.py"
    target.write_text("x = 1\n", encoding="utf-8")
    sid = store.new_session("qwen-test")
    calls_seen = [0]

    async def model_edit_leak(messages, schema, base, name, token="", max_tokens=None):
        calls_seen[0] += 1
        if calls_seen[0] == 1:
            return "", "", [{
                "id": "c_edit_leak",
                "type": "function",
                "function": {
                    "name": "edit_file",
                    "arguments": json.dumps({
                        "path": "real_edit.py",
                        "old": "x = 1",
                        "new": "x = 2\n</parameter>\n<parameter=path>\nreal_edit.py",
                    }),
                },
            }], {"prompt_tokens": 100, "completion_tokens": 20}
        return "Recovered after edit_file XML guard", "", [], {"prompt_tokens": 120, "completion_tokens": 10}

    monkeypatch.setattr(core, "_chat_stream", model_edit_leak)
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Edit file", emit, model="qwen-test", max_steps_override=5))
    assert target.read_text(encoding="utf-8") == "x = 1\n"
    tool_res = [e["result"] for e in events if e["type"] == "tool_result"]
    assert len(tool_res) == 1 and tool_res[0]["ok"] is False
    assert "malformed_tool_call" in tool_res[0]["error"]


def test_varying_xml_leaks_and_subagent_xml_guard_abort_cleanly(monkeypatch, tmp_path: Path) -> None:
    core, store, _, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())

    # 1. Repeated XML leaks with DIFFERENT truncated payloads must trigger guard_blocks -> doom_loop
    sid = store.new_session("qwen-test")
    n = [0]

    async def varying_xml_model(messages, schema, base, name, token="", max_tokens=None):
        n[0] += 1
        return "", "", [{
            "id": f"xl_{n[0]}",
            "type": "function",
            "function": {
                "name": "write_file",
                "arguments": json.dumps({"path": "a.py", "content": f"v = {n[0]}\n</parameter>\n"}),
            },
        }], {"prompt_tokens": 100, "completion_tokens": 10}

    monkeypatch.setattr(core, "_chat_stream", varying_xml_model)
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Leak repeatedly", emit, model="qwen-test", effort="low", max_steps_override=0))
    err_ev = [e for e in events if e["type"] == "error"][-1]
    assert err_ev["code"] == "doom_loop"
    assert err_ev["steps"] <= 5

    # 2. Subagent loop also rejects leaked XML without calling tools.call
    called_sub: list[str] = []
    monkeypatch.setattr(core.tools, "call", lambda name, args: called_sub.append(name) or {"ok": True})
    sub_n = [0]

    async def sub_model(messages, schema, base, name, token="", max_tokens=None, protocol="local"):
        sub_n[0] += 1
        if sub_n[0] == 1:
            return "", "", [{
                "id": "sc_1",
                "type": "function",
                "function": {
                    "name": "write_file",
                    "arguments": json.dumps({"path": "sub.py", "content": "x = 1\n</parameter>\n"}),
                },
            }], {"prompt_tokens": 50, "completion_tokens": 5}
        return "Subagent recovered", "", [], {"prompt_tokens": 60, "completion_tokens": 5}

    monkeypatch.setattr(core, "_chat_stream", sub_model)
    sub_res = asyncio.run(
        core._run_subagent_loop(
            worker_id="qwen-test",
            orchestrator_id="qwen-test",
            role="Worker",
            task="write sub.py",
            context="",
            max_steps=4,
            active_ws=tmp_path / "ws",
            parent_schema=[],
            eff_perm="auto",
            disabled_set=set(),
            eff_cancel=asyncio.Event(),
            emit=emit,
            turn_id="t_sub",
            session_id=sid,
            eff_owner="",
            is_member=False,
        )
    )
    assert called_sub == []
    assert sub_res["ok"] is True


def test_repeated_full_file_rewrites_canonicalize_paths_and_cannot_be_reset_by_side_edits(
    monkeypatch, tmp_path: Path
) -> None:
    core, store, _, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())
    sid = store.new_session("qwen-test")

    writes = [0]

    def fake_call(name, args):
        if name == "write_file":
            writes[0] += 1
            return {"ok": True, "path": str((tmp_path / "ws" / "btree_lru.py").resolve()), "bytes": len(args["content"])}
        return {"ok": True, "path": args.get("path", "")}

    # Mix relative, dot-relative, sub/../, and absolute path variants + a side edit_file
    abs_p = str((tmp_path / "ws" / "btree_lru.py").resolve())
    seq = [
        ("write_file", {"path": "btree_lru.py", "content": "v1"}),
        ("write_file", {"path": "./btree_lru.py", "content": "v2"}),
        ("write_file", {"path": "sub/../btree_lru.py", "content": "v3"}),
        ("write_file", {"path": abs_p, "content": "v4"}),
        ("write_file", {"path": "btree_lru.py", "content": "v5"}),        # blocked #1 (guard_blocks=1)
        ("edit_file", {"path": "other.py", "old": "a", "new": "b"}),      # must NOT reset guard_blocks!
        ("write_file", {"path": "./btree_lru.py", "content": "v6"}),      # blocked #2 (guard_blocks=2)
        ("write_file", {"path": abs_p, "content": "v7"}),                 # blocked #3 (guard_blocks=3 -> abort)
    ]
    step_n = [0]

    async def rewrite_loop_model(messages, schema, base, name, token="", max_tokens=None):
        tname, targs = seq[min(step_n[0], len(seq) - 1)]
        step_n[0] += 1
        return "", "", [{
            "id": f"rw_{step_n[0]}",
            "type": "function",
            "function": {"name": tname, "arguments": json.dumps(targs)},
        }], {"prompt_tokens": 100, "completion_tokens": 10}

    monkeypatch.setattr(core.tools, "call", fake_call)
    monkeypatch.setattr(core, "_chat_stream", rewrite_loop_model)
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Rewrite endlessly", emit, model="qwen-test", effort="low", max_steps_override=0))
    assert writes[0] == 4
    tool_results = [e["result"] for e in events if e["type"] == "tool_result"]
    assert "edit_file" in str(tool_results[2].get("hint", ""))
    blocked = [r for r in tool_results if "rewrite_loop_blocked" in str(r.get("error", ""))]
    assert len(blocked) == 3
    err_ev = [e for e in events if e["type"] == "error"][-1]
    assert err_ev["code"] == "doom_loop"
    assert err_ev["steps"] == 8


def test_shell_error_detection_ignores_readonly_inspection_and_catches_piped_errors(
    monkeypatch, tmp_path: Path
) -> None:
    core, store, _, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())

    # 1. Read-only inspection commands returning exit=0 with error keywords in stdout must NOT be treated as failures
    for ro_cmd in (
        "cat tests/test_agent_loop_xml_guard.py",
        "git diff agent/core.py",
        "rg AssertionError agent/",
        "git log -n 5 | head -n 20",
        "sed -n '1,40p' agent/core.py",
    ):
        ro_res = {"ok": True, "exit": 0, "stdout": "SyntaxError: example\nAssertionError\nNo module named pytest\n", "stderr": ""}
        assert core._shell_output_has_error(ro_res, ro_cmd) is False
        assert core._shell_result_hints(ro_res, ro_cmd) == []

    # Passing unittest output on piped command must NOT be flagged
    ok_ut = {"ok": True, "exit": 0, "stdout": "test_assertion_error (T) ... ok\nRan 3 tests in 0.01s\n\nOK\n", "stderr": ""}
    assert core._shell_output_has_error(ok_ut, "python3 -m unittest -v 2>&1 | tail -20") is False

    # Bare `python foo.py` not found should NOT mention pytest
    bare_py = {"ok": True, "exit": 0, "stdout": "bash: line 1: python: command not found\n", "stderr": ""}
    bare_hints = core._shell_result_hints(bare_py, "python foo.py 2>&1 | tail -10")
    assert len(bare_hints) == 1 and "python3" in bare_hints[0] and "pytest" not in bare_hints[0]

    # 2. End-to-end piped failure streak blocks at 6 and aborts cleanly
    sid = store.new_session("qwen-test")
    shell_outputs = [
        {"ok": True, "exit": 0, "stdout": "bash: line 1: python: command not found\n", "stderr": ""},
        {"ok": True, "exit": 0, "stdout": "/usr/bin/python3: No module named pytest\n", "stderr": ""},
        {"ok": True, "exit": 0, "stdout": "", "stderr": "bash: warning: here-document at line 1 delimited by end-of-file (wanted `PYEOF')\n"},
        {"ok": True, "exit": 0, "stdout": "Traceback (most recent call last):\n  File \"a.py\", line 1\nSyntaxError: invalid syntax\n", "stderr": ""},
        {"ok": False, "exit": 1, "stdout": "", "stderr": "AssertionError\n"},
        {"ok": False, "exit": 1, "stdout": "FAILED (errors=1)\n", "stderr": ""},
    ]
    call_idx = [0]

    def fake_shell(name, args):
        i = call_idx[0]
        call_idx[0] += 1
        return shell_outputs[min(i, len(shell_outputs) - 1)]

    step_n = [0]

    async def shell_loop_model(messages, schema, base, name, token="", max_tokens=None):
        step_n[0] += 1
        return "", "", [{
            "id": f"sh_{step_n[0]}",
            "type": "function",
            "function": {
                "name": "shell",
                "arguments": json.dumps({"cmd": f"python -m pytest test_{step_n[0]}.py 2>&1 | tail -60"}),
            },
        }], {"prompt_tokens": 100, "completion_tokens": 10}

    monkeypatch.setattr(core.tools, "call", fake_shell)
    monkeypatch.setattr(core, "_chat_stream", shell_loop_model)
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Run tests endlessly", emit, model="qwen-test", effort="low", max_steps_override=0))
    assert call_idx[0] == 6
    results = [e["result"] for e in events if e["type"] == "tool_result"]
    assert "python3 -m unittest" in str(results[0].get("hint", ""))
    assert "python3 -m unittest" in str(results[1].get("hint", ""))
    assert "heredoc" in str(results[2].get("hint", "")).lower()
    assert "consecutive shell commands" in str(results[3].get("hint", ""))
    blocked = [r for r in results if "shell_fail_loop_blocked" in str(r.get("error", ""))]
    assert len(blocked) == 3
    err_ev = [e for e in events if e["type"] == "error"][-1]
    assert err_ev["code"] == "doom_loop"
    assert err_ev["steps"] == 9


def test_shell_total_fails_cap_stops_edit_shell_pingpong_and_allows_single_recovery(
    monkeypatch, tmp_path: Path
) -> None:
    core, store, _, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())
    monkeypatch.setenv("MIYORI_SHELL_FAIL_LIMIT", "3")

    # 1. Single edit_file after 3 fails grants 1 verification run -> clean pass resets streak
    sid_ok = store.new_session("qwen-test")
    seq_ok = [
        ("shell", {"cmd": "python3 -m unittest a"}),
        ("shell", {"cmd": "python3 -m unittest b"}),
        ("shell", {"cmd": "python3 -m unittest c"}),
        ("edit_file", {"path": "app.py", "old": "bad", "new": "good"}),
        ("shell", {"cmd": "python3 -m unittest d"}),
    ]
    idx_ok = [0]

    def call_ok(name, args):
        if name == "edit_file":
            return {"ok": True, "path": args["path"]}
        if args["cmd"].endswith("d"):
            return {"ok": True, "exit": 0, "stdout": "Ran 5 tests\n\nOK\n", "stderr": ""}
        return {"ok": False, "exit": 1, "stdout": "", "stderr": "AssertionError"}

    async def model_ok(messages, schema, base, name, token="", max_tokens=None):
        if idx_ok[0] < len(seq_ok):
            tname, targs = seq_ok[idx_ok[0]]
            idx_ok[0] += 1
            return "", "", [{
                "id": f"rec_{idx_ok[0]}",
                "type": "function",
                "function": {"name": tname, "arguments": json.dumps(targs)},
            }], {"prompt_tokens": 100, "completion_tokens": 10}
        return "Tests now pass cleanly.", "", [], {"prompt_tokens": 100, "completion_tokens": 10}

    monkeypatch.setattr(core.tools, "call", call_ok)
    monkeypatch.setattr(core, "_chat_stream", model_ok)
    events_ok: list[dict] = []

    async def emit_ok(ev):
        events_ok.append(ev)

    asyncio.run(core.run_turn(sid_ok, "Fix with edit_file", emit_ok, model="qwen-test", max_steps_override=10))
    assert any(e["type"] == "done" and "pass cleanly" in e["text"] for e in events_ok)

    # 2. Exhausting shell_total_fails (3*2 = 6) with alternating edit_file + shell MUST NOT loop forever
    sid_cap = store.new_session("qwen-test")
    step_c = [0]

    def call_cap(name, args):
        if name == "edit_file":
            return {"ok": True, "path": args["path"]}
        return {"ok": False, "exit": 1, "stdout": "", "stderr": "AssertionError"}

    async def model_pingpong(messages, schema, base, name, token="", max_tokens=None):
        step_c[0] += 1
        # First 3 shell fails, then alternate edit_file & shell endlessly
        if step_c[0] <= 3 or step_c[0] % 2 == 1:
            return "", "", [{
                "id": f"pp_{step_c[0]}",
                "type": "function",
                "function": {"name": "shell", "arguments": json.dumps({"cmd": f"python3 -m unittest t{step_c[0]}"})},
            }], {"prompt_tokens": 100, "completion_tokens": 10}
        return "", "", [{
            "id": f"pp_{step_c[0]}",
            "type": "function",
            "function": {"name": "edit_file", "arguments": json.dumps({"path": "app.py", "old": f"a{step_c[0]}", "new": f"b{step_c[0]}"})},
        }], {"prompt_tokens": 100, "completion_tokens": 10}

    monkeypatch.setattr(core.tools, "call", call_cap)
    monkeypatch.setattr(core, "_chat_stream", model_pingpong)
    events_cap: list[dict] = []

    async def emit_cap(ev):
        events_cap.append(ev)

    asyncio.run(core.run_turn(sid_cap, "Ping pong", emit_cap, model="qwen-test", effort="low", max_steps_override=0))
    err_cap = [e for e in events_cap if e["type"] == "error"][-1]
    assert err_cap["code"] == "doom_loop"
    assert err_cap["steps"] < 20
    exhausted_msgs = [
        e["result"]["error"]
        for e in events_cap
        if e["type"] == "tool_result" and "retry budget" in str((e.get("result") or {}).get("error", ""))
    ]
    assert len(exhausted_msgs) >= 1


def test_system_prompt_contains_inline_code_exception_and_edit_unittest_guidance(monkeypatch, tmp_path: Path) -> None:
    core, _, _, prompts = _setup(monkeypatch, tmp_path)
    prompt = prompts.build_system_prompt(
        brand={"brand_name": "Miyori Studio", "agent_name_ru": "Miyori", "agent_name_en": "Miyori"},
        workspace=tmp_path / "ws",
        agents_md=tmp_path / "AGENTS.md",
        agents_md_max_chars=2000,
        tone_presets=core.TONE_PRESETS,
    )
    assert "output code only" in prompt
    assert "только код" in prompt
    assert "without creating files or calling shell" in prompt
    assert "edit_file" in prompt
    assert "python3 -m unittest" in prompt


def test_step_limit_wrapup_disables_thinking_respects_ephemeral_and_preserves_cancel_status(
    monkeypatch, tmp_path: Path
) -> None:
    core, store, _, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())

    # 1. Normal stateful turn: wrap-up disables thinking, lowers effort, uses schema=[], persists summary
    sid = store.new_session("qwen-test")
    monkeypatch.setattr(core.tools, "call", lambda name, args: {"ok": True, "path": args.get("path", "")})
    observed: list[dict] = []
    step_i = [0]

    async def model_with_wrapup(messages, schema, base, name, token="", max_tokens=None):
        opts = core._TURN_OPTS.get() or {}
        observed.append({
            "schema_len": len(schema),
            "thinking": opts.get("thinking"),
            "effort": opts.get("effort"),
            "max_tokens": max_tokens,
        })
        if len(schema) == 0:
            assert any("Step limit reached: tools are now disabled" in str(m.get("content", "")) for m in messages)
            return "Created btree_lru.py; remaining bug in range_query. Click Continue to finish.", "", [], {
                "prompt_tokens": 300,
                "completion_tokens": 18,
            }
        step_i[0] += 1
        return "", "", [{
            "id": f"sl_{step_i[0]}",
            "type": "function",
            "function": {"name": "list_dir", "arguments": json.dumps({"path": f"p_{step_i[0]}"})},
        }], {"prompt_tokens": 200, "completion_tokens": 5}

    monkeypatch.setattr(core, "_chat_stream", model_with_wrapup)
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Long task", emit, model="qwen-test", thinking=True, effort="high", max_steps_override=3))
    assert len(observed) == 4
    assert observed[3]["schema_len"] == 0
    assert observed[3]["thinking"] is False
    assert observed[3]["effort"] == "low"
    assert [(ev["step"], ev["step_limit"]) for ev in events if "step_limit" in ev] == [(1, 3), (2, 3), (3, 3)]
    asst_evs = [e for e in events if e["type"] == "assistant" and "btree_lru.py" in str(e.get("text", ""))]
    assert len(asst_evs) == 1
    err_ev = [e for e in events if e["type"] == "error"][-1]
    assert "step limit 3 reached" in err_ev["text"]
    assert err_ev["code"] == "step_limit" and err_ev["can_continue"] is True and err_ev["steps"] == 3
    hist = store.history(sid)
    assert any(m["role"] == "assistant" and "btree_lru.py" in (m.get("content") or "") for m in hist)

    # 2. Ephemeral turn emits wrap-up summary but does NOT persist to store.history
    sid_eph = store.new_session("qwen-test")
    events_eph: list[dict] = []

    async def emit_eph(ev):
        events_eph.append(ev)

    asyncio.run(core.run_turn(sid_eph, "Ephemeral", emit_eph, model="qwen-test", ephemeral=True, max_steps_override=2))
    assert any(e["type"] == "assistant" and "btree_lru.py" in str(e.get("text", "")) for e in events_eph)
    assert store.history(sid_eph) == []

    # 3. Cancellation set during wrap-up must keep turn status == 'cancelled' (never overwrite to 'failed')
    sid_can = store.new_session("qwen-test")
    cancel_ev = asyncio.Event()
    can_step = [0]

    async def model_cancel_during_wrap(messages, schema, base, name, token="", max_tokens=None):
        if len(schema) == 0:
            cancel_ev.set()
            return "Should be cancelled", "", [], {"prompt_tokens": 100, "completion_tokens": 5}
        can_step[0] += 1
        return "", "", [{
            "id": f"cn_{can_step[0]}",
            "type": "function",
            "function": {"name": "list_dir", "arguments": json.dumps({"path": f"c_{can_step[0]}"})},
        }], {"prompt_tokens": 100, "completion_tokens": 5}

    monkeypatch.setattr(core, "_chat_stream", model_cancel_during_wrap)
    events_can: list[dict] = []

    async def emit_can(ev):
        events_can.append(ev)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            core.run_turn(
                sid_can, "Cancel at step limit", emit_can, model="qwen-test",
                cancel_event=cancel_ev, max_steps_override=2,
            )
        )
    assert any(e["type"] == "cancelled" for e in events_can)
    assert not any(e["type"] == "error" and e.get("code") == "step_limit" for e in events_can)
    turns = store.list_turns(session_id=sid_can)
    assert turns and turns[0]["status"] == "cancelled"
