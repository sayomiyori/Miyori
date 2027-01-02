"""A successful HTTP handshake can still be followed by a failed model turn."""
import asyncio
import json
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import app, core, providers, store


def _serve(monkeypatch, *events):
    data = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"

    def client(*args):
        return httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=data)))

    monkeypatch.setattr(core, "_http_client", client)
    monkeypatch.setattr(providers, "_http_client", client)


def _round(protocol):
    return asyncio.run(core._chat_stream(
        [{"role": "user", "content": "hello"}], [], "http://127.0.0.1:8003", "mock", protocol=protocol,
    ))


@pytest.mark.parametrize("protocol", ["local", "openai", "anthropic"])
@pytest.mark.parametrize("partial", [False, True])
def test_stream_error_rejects_partial_output(monkeypatch, protocol, partial):
    events = []
    if partial:
        events.append({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "yes"}}
                      if protocol == "anthropic" else {"choices": [{"delta": {"content": "yes"}}]})
    error = {"error": {"message": "raw upstream detail"}}
    if protocol == "anthropic":
        error["type"] = "error"
    _serve(monkeypatch, *events, error)
    with pytest.raises(RuntimeError, match="stream error") as exc:
        _round(protocol)
    assert "raw upstream detail" not in str(exc.value)


@pytest.mark.parametrize("protocol", ["local", "openai", "anthropic"])
def test_failed_stream_does_not_execute_pending_tool(monkeypatch, tmp_path, protocol):
    monkeypatch.setattr(store, "DB", tmp_path / "turns.sqlite")
    monkeypatch.setattr(core, "WORKSPACE", tmp_path)
    monkeypatch.setattr(core, "AGENTS_MD", tmp_path / "AGENTS.md")
    monkeypatch.setattr(core, "AUTO_START", False)
    monkeypatch.setattr(core, "_mcp_ready", True)
    monkeypatch.setattr(core, "_mcp_servers", [])
    monkeypatch.setattr(core, "endpoint_info", lambda model: ("http://127.0.0.1:8003", "mock", "", protocol, 524288))
    call = Mock(return_value={"ok": True})
    monkeypatch.setattr(core.tools, "call", call)
    if protocol == "anthropic":
        tool = {"type": "content_block_start", "index": 0,
                "content_block": {"type": "tool_use", "name": "read_file", "id": "c1", "input": {}}}
    else:
        tool = {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "c1", "function": {"name": "read_file", "arguments": '{"path":"a"}'}}
        ]}}]}
    _serve(monkeypatch, tool, {"type": "error", "error": {"message": "disconnected"}})
    sid = store.new_session("mock", owner="admin")
    events = []

    async def emit(ev):
        events.append(ev)

    asyncio.run(core.run_turn(sid, "read a", emit, "mock", owner="admin", turn_id="test-stream",
                              agent_mode="direct", max_steps_override=1))
    call.assert_not_called()
    assert store.get_turn("test-stream")["status"] == "failed"
    assert any(ev["type"] == "error" and "stream error" in ev["text"] for ev in events)
    assert not any(ev["type"] in ("tool", "done") for ev in events)


@pytest.mark.parametrize("protocol", ["local", "openai"])
@pytest.mark.parametrize("failure", [{"finish_reason": "error"}, {"error": {"message": "failed"}}])
def test_choice_error_invalidates_earlier_tool_call(monkeypatch, protocol, failure):
    call = {"index": 0, "id": "c1", "function": {"name": "read_file", "arguments": "{}"}}
    _serve(monkeypatch, {"choices": [{"delta": {"tool_calls": [call]}}]},
           {"choices": [{"index": 0, "delta": {}, **failure}]})
    with pytest.raises(RuntimeError, match="stream error"):
        _round(protocol)


def test_normal_stream_allows_null_error_and_usage(monkeypatch):
    _serve(monkeypatch, {"error": None, "choices": [{"delta": {"content": "yes"}}]},
           {"choices": [], "usage": {"completion_tokens": 1}})
    text, _, calls, usage = _round("openai")
    assert (text, calls, usage["completion_tokens"]) == ("yes", [], 1)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("error,code,status", [
    ("raw backend detail", "turn_failed", 502),
    ("context_exceeds_model_limit: prompt too long", "context_exceeds_model_limit", 400),
    (None, "turn_cancelled", 409),
])
def test_v1_failed_turn_is_not_a_successful_completion(monkeypatch, tmp_path, stream, error, code, status):
    monkeypatch.setattr(store, "DB", tmp_path / "chat.sqlite")
    monkeypatch.setattr(app, "auth_openai", lambda request: "admin")
    monkeypatch.setattr(app, "default_model", lambda: "mock")

    async def fail(sid, text, emit, *args, **kwargs):
        await emit({"type": "assistant", "text": "unfinished"})
        await emit({"type": "cancelled"} if error is None else {"type": "error", "text": error})

    monkeypatch.setattr(core, "run_turn", fail)
    with TestClient(app.app) as client:
        response = client.post("/v1/chat/completions", json={
            "model": "miyori-agent", "stream": stream, "stream_options": {"include_usage": True},
            "messages": [{"role": "user", "content": "hello"}],
        })
    assert "raw backend detail" not in response.text
    if stream:
        assert response.status_code == 200
        frames = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
        assert frames[-1] == "[DONE]"
        assert json.loads(frames[-2])["error"]["code"] == code
        assert all(choice["finish_reason"] is None for frame in frames[:-1]
                   for choice in json.loads(frame).get("choices", []))
        assert not any("usage" in json.loads(frame) for frame in frames[:-1])
    else:
        assert response.status_code == status
        assert response.json()["error"]["code"] == code
        assert "choices" not in response.json()
