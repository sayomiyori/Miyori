"""Tests for Two-Tier Non-Silent Context Auto-Compression & Memory Preservation."""
from __future__ import annotations

import asyncio
import importlib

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
    monkeypatch.setenv("MIYORI_MASK_TOOL_MIN_CHARS", "400")

    from agent import app as agent_app, core, store
    importlib.reload(store)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    monkeypatch.setattr(core.tools, "schemas", lambda: [])
    return TestClient(agent_app.app), core, store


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


def test_tier1_observation_masking_avoids_llm_summary_and_keeps_sys_intact(monkeypatch, tmp_path):
    _, core, store = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry(1650))

    sid = store.new_session("qwen-test")
    store.append(sid, "user", "Check file alpha")
    store.append(sid, "assistant", "", {"tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]})
    store.append(sid, "tool", "X" * 4200, {"tool_call_id": "c1", "name": "read_file"})
    store.append(sid, "assistant", "Saw alpha.")
    store.append(sid, "user", "Check beta")
    store.append(sid, "assistant", "Done beta.")

    calls = []

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        calls.append([m.get("role") for m in messages])
        # Verify Tier 1 masked old tool output while preserving index-0 system prompt
        assert messages[0]["role"] == "system"
        assert any(
            m.get("role") == "tool" and str(m.get("content", "")).startswith("[Observation masked: tool=read_file")
            for m in messages
        )
        return "Masked ok.", "", [], {"prompt_tokens": 500, "completion_tokens": 10}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)
    events = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "Continue", emit, model="qwen-test"))

    assert len(calls) == 1  # zero extra summarizer LLM calls
    comp_events = [e for e in events if e["type"] == "compacted"]
    assert len(comp_events) == 1
    assert comp_events[0]["mode"] == "auto"
    assert comp_events[0]["tier"] == "mask"
    assert comp_events[0]["masked_tools"] == 1
    assert any(e["type"] == "done" and e["text"] == "Masked ok." for e in events)


def test_tier2_handoff_preserves_tool_pairs_saves_snapshot_and_memories(monkeypatch, tmp_path):
    client, core, store = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry(3200))

    sid = store.new_session("qwen-test")
    for idx in range(5):
        store.append(sid, "user", f"Turn {idx}: " + ("Z" * 1600))
        store.append(sid, "assistant", "", {"tool_calls": [{"id": f"t{idx}", "type": "function", "function": {"name": "shell", "arguments": "{}"}}]})
        store.append(sid, "tool", f"Out {idx} ok", {"tool_call_id": f"t{idx}", "name": "shell"})
        store.append(sid, "assistant", f"Reply {idx}: " + ("W" * 1200))

    stream_calls = 0

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        nonlocal stream_calls
        stream_calls += 1
        if "5 exact markdown sections" in str(messages[0].get("content", "")):
            return (
                "## Goal & Constraints\nKeep 1C sync intact.\n## Active Work & Next Steps\nFinish checks.\n"
                "<durable_memories>\n- Target 1C OData uses UTF-8 timestamps.\n</durable_memories>",
                "", [], {},
            )
        # Ensure compacted tail never begins with an orphaned tool message
        assert messages[1]["content"].startswith("[Auto-compact checkpoint")
        assert messages[2]["role"] != "tool"
        return "Resumed with memory.", "", [], {"prompt_tokens": 800, "completion_tokens": 12}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)
    events = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "What next?", emit, model="qwen-test"))

    assert stream_calls == 2
    comp_events = [e for e in events if e["type"] == "compacted"]
    assert len(comp_events) == 1
    assert comp_events[0]["tier"] == "summary"
    assert len(comp_events[0]["saved_memories"]) == 1
    assert "<durable_memories>" not in comp_events[0]["summary_preview"]

    # Snapshot saved & accessible via HTTP endpoint
    auth = ("tester", "test-pass")
    rcmp = client.get(f"/api/sessions/{sid}/compactions", auth=auth, headers={"X-Miyori-Request": "1"})
    assert rcmp.status_code == 200
    snaps = rcmp.json()["compactions"]
    assert len(snaps) == 1
    assert snaps[0]["mode"] == "auto"
    assert snaps[0]["tier"] == "summary"

    # Durable memory persisted & deduplicated
    mems = store.list_memories()
    assert any("Target 1C OData uses UTF-8 timestamps." in m["content"] for m in mems)
    assert store.add_memory_if_new("target 1C odata uses utf-8 timestamps.", scope="global") is None


def test_512k_guardrail_rejects_when_disabled_or_uncompressible(monkeypatch, tmp_path):
    _, core, store = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry(1500))

    sid = store.new_session("qwen-test")
    # Case 1: auto_compact=False rejects on oversized history
    for idx in range(4):
        store.append(sid, "user", f"Msg {idx}: " + ("Q" * 1600))
    events_off = []

    async def emit_off(ev):
        events_off.append(ev)

    asyncio.run(core.run_turn(sid, "Too big", emit_off, model="qwen-test", auto_compact=False))
    assert any(e["type"] == "error" and "context_exceeds_model_limit" in e["text"] for e in events_off)

    # Case 2: single oversized message (> 100%) cannot be compacted away -> still fails loudly
    sid2 = store.new_session("qwen-test")
    events_giant = []

    async def emit_giant(ev):
        events_giant.append(ev)

    asyncio.run(core.run_turn(sid2, "G" * 8000, emit_giant, model="qwen-test", auto_compact=True))
    assert any(e["type"] == "error" and "context_exceeds_model_limit" in e["text"] for e in events_giant)


def test_manual_compact_endpoint_uses_snapshots_and_memories(monkeypatch, tmp_path):
    client, core, store = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "model_registry", _StubRegistry(524288))
    sid = store.new_session("qwen-test")
    for idx in range(6):
        store.append(sid, "user", f"Step {idx}")
        store.append(sid, "assistant", f"Answer {idx}")

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        return "## Goal & Constraints\nManual.\n<durable_memories>\n- Always test on staging first.\n</durable_memories>", "", [], {}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)
    auth = ("tester", "test-pass")
    res = client.post(f"/api/sessions/{sid}/compact", auth=auth, headers={"X-Miyori-Request": "1"})
    assert res.status_code == 200
    body = res.json()
    assert body["compacted"] is True
    assert body["mode"] == "manual"
    assert len(body["saved_memories"]) == 1
