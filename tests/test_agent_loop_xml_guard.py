"""Tests for XML tool-call leak guard, full-file rewrite / failing-shell anti-loop,
inline-code prompt rule, and step_limit final wrap-up summary.
"""
from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path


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


def test_detect_leaked_tool_xml_blocks_corrupted_payloads_without_false_positives(monkeypatch, tmp_path: Path) -> None:
    core, store, tools, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())

    # 1. Pure helper edge cases
    assert core._detect_leaked_tool_xml("write_file", {"path": "a.py", "content": "print(1)\n</parameter>\n<parameter=path>\na.py"}) is not None
    assert core._detect_leaked_tool_xml("edit_file", {"path": "a.py", "old_text": "</parameter>", "new_text": ""}) is None
    assert core._detect_leaked_tool_xml("edit_file", {"path": "a.py", "old_text": "x", "new_text": "y\n</parameter>\n"}) is not None
    assert core._detect_leaked_tool_xml("shell", {"cmd": "cat > a.py << 'EOF'\nprint(1)\n</parameter>\nEOF"}) is not None
    # Legitimate sed cleanup and Python string literals must NOT be rejected
    assert core._detect_leaked_tool_xml("shell", {"cmd": "sed -i '/^<\\/parameter>$/d' btree_lru.py"}) is None
    assert core._detect_leaked_tool_xml("write_file", {"path": "test.py", "content": 'assert "</parameter>" in err\n'}) is None

    # 2. End-to-end inside run_turn: leaked write_file must NEVER write to disk
    sid = store.new_session("qwen-test")
    executed: list[str] = []

    def fake_call(name, args):
        executed.append(name)
        return {"ok": True}

    calls_seen = [0]

    async def model_leak(messages, schema, base, name, token="", max_tokens=None):
        calls_seen[0] += 1
        if calls_seen[0] == 1:
            return "", "", [{
                "id": "c_leak",
                "type": "function",
                "function": {
                    "name": "write_file",
                    "arguments": json.dumps({
                        "path": "btree_lru.py",
                        "content": "def f():\n    return 1\n</parameter>\n<parameter=path>\nbtree_lru.py\n",
                    }),
                },
            }], {"prompt_tokens": 100, "completion_tokens": 20}
        return "Recovered after malformed tool call", "", [], {"prompt_tokens": 120, "completion_tokens": 10}

    monkeypatch.setattr(core.tools, "call", fake_call)
    monkeypatch.setattr(core, "_chat_stream", model_leak)
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Write file", emit, model="qwen-test", max_steps_override=5))
    assert executed == []
    assert not (tmp_path / "ws" / "btree_lru.py").exists()
    tool_res = [e["result"] for e in events if e["type"] == "tool_result"]
    assert len(tool_res) == 1
    assert tool_res[0]["ok"] is False
    assert "malformed_tool_call" in tool_res[0]["error"]


def test_repeated_full_file_rewrites_warn_and_block_rewrite_loop(monkeypatch, tmp_path: Path) -> None:
    core, store, _, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())
    sid = store.new_session("qwen-test")

    writes = [0]

    def fake_write(name, args):
        writes[0] += 1
        return {"ok": True, "path": args["path"], "bytes": len(args["content"])}

    step_n = [0]

    async def rewrite_loop_model(messages, schema, base, name, token="", max_tokens=None):
        step_n[0] += 1
        return "", "", [{
            "id": f"rw_{step_n[0]}",
            "type": "function",
            "function": {
                "name": "write_file",
                "arguments": json.dumps({"path": "btree_lru.py", "content": f"version = {step_n[0]}\n"}),
            },
        }], {"prompt_tokens": 100, "completion_tokens": 10}

    monkeypatch.setattr(core.tools, "call", fake_write)
    monkeypatch.setattr(core, "_chat_stream", rewrite_loop_model)
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Rewrite endlessly", emit, model="qwen-test", effort="low", max_steps_override=0))
    # Default limit is 4 full writes; writes 5, 6, 7 are blocked (doom_blocks == 3) -> aborts at step 7 (not 48!)
    assert writes[0] == 4
    tool_results = [e["result"] for e in events if e["type"] == "tool_result"]
    assert "edit_file" in str(tool_results[2].get("hint", ""))
    blocked = [r for r in tool_results if "rewrite_loop_blocked" in str(r.get("error", ""))]
    assert len(blocked) == 3
    err_ev = [e for e in events if e["type"] == "error"][-1]
    assert err_ev["code"] == "doom_loop"
    assert err_ev["steps"] < 12


def test_shell_error_streak_detects_piped_errors_emits_hints_and_blocks(monkeypatch, tmp_path: Path) -> None:
    core, store, _, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())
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
    # 6 failing shell runs execute, then calls 7, 8, 9 are blocked -> aborts cleanly as doom_loop at step 9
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


def test_shell_fail_streak_resets_on_clean_run_and_grants_one_retry_after_edit(monkeypatch, tmp_path: Path) -> None:
    core, store, _, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())
    monkeypatch.setenv("MIYORI_SHELL_FAIL_LIMIT", "3")
    sid = store.new_session("qwen-test")

    seq = [
        ("shell", {"cmd": "python3 -m unittest a"}),  # fail 1
        ("shell", {"cmd": "python3 -m unittest b"}),  # fail 2
        ("shell", {"cmd": "python3 -m unittest c"}),  # fail 3 (hits limit 3)
        ("edit_file", {"path": "app.py", "old_text": "bad", "new_text": "good"}),  # grants 1 verification run
        ("shell", {"cmd": "python3 -m unittest d"}),  # clean pass -> resets streak!
    ]
    idx = [0]

    def fake_call(name, args):
        if name == "edit_file":
            return {"ok": True, "path": args["path"]}
        if args["cmd"].endswith("d"):
            return {"ok": True, "exit": 0, "stdout": "Ran 5 tests\n\nOK\n", "stderr": ""}
        return {"ok": False, "exit": 1, "stdout": "", "stderr": "AssertionError"}

    async def model_recover(messages, schema, base, name, token="", max_tokens=None):
        if idx[0] < len(seq):
            tname, targs = seq[idx[0]]
            idx[0] += 1
            return "", "", [{
                "id": f"rec_{idx[0]}",
                "type": "function",
                "function": {"name": tname, "arguments": json.dumps(targs)},
            }], {"prompt_tokens": 100, "completion_tokens": 10}
        return "Tests now pass cleanly.", "", [], {"prompt_tokens": 100, "completion_tokens": 10}

    monkeypatch.setattr(core.tools, "call", fake_call)
    monkeypatch.setattr(core, "_chat_stream", model_recover)
    events: list[dict] = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Fix with edit_file", emit, model="qwen-test", max_steps_override=10))
    assert any(e["type"] == "done" and "pass cleanly" in e["text"] for e in events)
    assert not any("shell_fail_loop_blocked" in str((e.get("result") or {}).get("error", "")) for e in events if e["type"] == "tool_result")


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


def test_step_limit_runs_final_tool_free_summary_and_keeps_continue_contract(monkeypatch, tmp_path: Path) -> None:
    core, store, _, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry())
    sid = store.new_session("qwen-test")

    monkeypatch.setattr(core.tools, "call", lambda name, args: {"ok": True, "path": args.get("path", "")})
    observed_schemas: list[int] = []
    step_i = [0]

    async def model_with_wrapup(messages, schema, base, name, token="", max_tokens=None):
        observed_schemas.append(len(schema))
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

    asyncio.run(core.run_turn(sid, "Long task", emit, model="qwen-test", max_steps_override=3))
    # 3 tool steps (schema non-empty) + 1 final wrap-up call (schema empty)
    assert len(observed_schemas) == 4
    assert all(n > 0 for n in observed_schemas[:3])
    assert observed_schemas[3] == 0
    # Step status events stay strictly 1..3 (no extra step_limit status event)
    assert [(ev["step"], ev["step_limit"]) for ev in events if "step_limit" in ev] == [(1, 3), (2, 3), (3, 3)]
    # Assistant wrap-up summary emitted BEFORE the step_limit error event and persisted in history
    asst_evs = [e for e in events if e["type"] == "assistant" and "btree_lru.py" in str(e.get("text", ""))]
    assert len(asst_evs) == 1
    err_ev = [e for e in events if e["type"] == "error"][-1]
    assert "step limit 3 reached" in err_ev["text"]
    assert err_ev["code"] == "step_limit"
    assert err_ev["can_continue"] is True
    assert err_ev["steps"] == 3
    hist = store.history(sid)
    assert any(m["role"] == "assistant" and "btree_lru.py" in (m.get("content") or "") for m in hist)
