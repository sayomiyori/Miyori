"""Tests for agent speed fixes, thinking policy, compact skills, and multimodal Vision pass-through."""
from __future__ import annotations

import asyncio
import importlib
import json

from fastapi.testclient import TestClient

from agent import core, skills, store, tools


def test_skills_prompt_block_clips_descriptions_and_appends_overflow_hint(tmp_path, monkeypatch):
    sdir = tmp_path / "skills"
    for i in range(5):
        d = sdir / f"skill-{i}"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(
            f"---\nname: skill-{i}\ndescription: {'word ' * 30}\n---\n\nBody {i}\n",
            encoding="utf-8",
        )
    monkeypatch.setattr(skills, "SKILLS_DIR", sdir)
    monkeypatch.setenv("MIYORI_SKILL_PROMPT_LIMIT", "2")
    monkeypatch.setenv("MIYORI_SKILL_DESC_MAX", "40")
    skills.load()

    block = skills.prompt_block()
    assert "skill-0:" in block
    assert "skill-1:" in block
    assert "skill-2:" not in block
    assert "(+3 more skills; call skill_list to browse)" in block
    for line in block.splitlines():
        if line.startswith("- skill-"):
            assert len(line) < 60

    # index() still retains full descriptions up to 400 chars
    assert len(skills.index()[0]["description"]) > 100


def test_estimate_tokens_caps_base64_image_cost():
    huge_b64 = "data:image/png;base64," + ("A" * 400_000)
    msgs = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "Inspect this screenshot"},
            {"type": "image_url", "image_url": {"url": huge_b64}},
        ],
    }]
    est = core.estimate_tokens(msgs)
    assert est < 3000


def test_working_context_keeps_platform_default_when_switching_profiles(monkeypatch):
    from types import SimpleNamespace

    registry = SimpleNamespace(
        PLATFORM_CONTEXT_DEFAULT=524288,
        context_limits=lambda model: (
            {"default": 262144, "max": 262144} if model == "small"
            else {"default": 524288, "max": 1048576}
        ),
    )
    monkeypatch.setattr(core, "model_registry", registry)
    assert core._working_context_for("large") == 524288
    assert core._working_context_for("api:larger", api_ctx_max=1000000) == 524288
    assert core._working_context_for("small") == 262144
    assert core._context_max_for("large") == 1048576
    monkeypatch.setattr(core, "estimate_tokens", lambda _: 524200)
    allowance, error = core._context_budget("large", [], desired_max_tokens=4096)
    assert allowance == 0 and "allows 524288" in error


def test_chat_stream_sends_enable_thinking_false_by_default(monkeypatch):
    captured: list[dict] = []
    metrics: list[dict] = []

    class _FakeResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"ok"}}],"usage":{"total_tokens":5}}'
            yield 'data: {"choices":[],"timings":{"predicted_per_second":42.5}}'
            yield "data: [DONE]"

    class _FakeClient:
        def __init__(self, timeout=None, **kwargs):
            captured.append({"init_kwargs": kwargs})

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def stream(self, method, url, json=None, headers=None):
            captured.append({"url": url, "json": json})
            return _FakeResp()

    monkeypatch.delenv("MIYORI_CHAT_TEMPLATE_KWARGS", raising=False)
    monkeypatch.setattr(core.httpx, "AsyncClient", _FakeClient)
    monkeypatch.setattr(core, "record_model_metrics", lambda model_id, **kw: metrics.append({"id": model_id, **kw}))

    content, reasoning, calls, usage = asyncio.run(
        core._chat_stream(
            [{"role": "user", "content": "hi"}], [], "http://127.0.0.1:8003", "qwen4",
            max_tokens=512, record_model_id="qwen4-test",
        )
    )
    assert content == "ok"
    assert (metrics[0]["id"], metrics[0]["decode_tok_s"]) == ("qwen4-test", 42.5)
    assert captured[0]["init_kwargs"].get("trust_env") is False
    assert captured[1]["json"]["max_tokens"] == 512
    assert captured[1]["json"]["chat_template_kwargs"] == {"enable_thinking": False}

    monkeypatch.setenv("MIYORI_CHAT_TEMPLATE_KWARGS", "{}")
    asyncio.run(core._chat_stream([{"role": "user", "content": "hi"}], [], "http://127.0.0.1:8003", "qwen4"))
    assert "chat_template_kwargs" not in captured[3]["json"]


def test_run_turn_clamps_budget_and_forwards_multimodal_user_content(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "sessions.sqlite")
    monkeypatch.setattr(core, "WORKSPACE", tmp_path)
    monkeypatch.setattr(core, "MCP_CONFIG", tmp_path / "no-mcp.json")
    monkeypatch.setattr(core, "AUTO_START", False)
    monkeypatch.setattr(skills, "SKILLS_DIR", tmp_path / "skills")
    skills.load()

    fake_reg = type("Reg", (), {
        "model_for_role": staticmethod(lambda role: "qwen4-35b-a3b"),
        "base_for": staticmethod(lambda m: "http://127.0.0.1:8003"),
        "token_for": staticmethod(lambda m: ""),
        "context_limits": staticmethod(lambda m: {"default": 524288, "max": 524288}),
        "online": staticmethod(lambda m: True),
        "profiles": staticmethod(lambda: {}),
        "status": staticmethod(lambda: {"models": []}),
    })()
    monkeypatch.setattr(core, "model_registry", fake_reg)
    monkeypatch.setattr(core, "_context_budget", lambda model, msgs: (777, None))

    seen: list[dict] = []

    async def fake_stream(messages, schema, base, name, token="", max_tokens=None):
        seen.append({"messages": messages, "max_tokens": max_tokens})
        return "saw image", "", [], {"total_tokens": 10}

    monkeypatch.setattr(core, "_chat_stream", fake_stream)
    monkeypatch.setattr(tools, "SCHEMA", list(tools.SCHEMA))
    monkeypatch.setattr(tools, "REGISTRY", dict(tools.REGISTRY))

    sid = store.new_session("qwen4-35b-a3b")
    events: list[dict] = []

    async def emit(ev: dict) -> None:
        events.append(ev)

    mm = [
        {"type": "text", "text": "describe"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]
    asyncio.run(core.run_turn(sid, "describe", emit, history=[], user_content=mm))

    assert seen[0]["max_tokens"] == 777
    assert seen[0]["messages"][-1] == {"role": "user", "content": mm}
    assert store.messages(sid)[0]["content"] == "describe"


def test_v1_chat_preserves_multimodal_reuses_session_and_disables_buffering(tmp_path, monkeypatch):
    monkeypatch.setenv("MIYORI_PASS", "secret")
    monkeypatch.setenv("MIYORI_USER", "user")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))

    import agent.app as agent_app
    importlib.reload(agent_app)

    recorded: list[dict] = []

    async def fake_run_turn(sid, text, emit, model=None, history=None, user_content=None):
        recorded.append({"sid": sid, "text": text, "user_content": user_content})
        await emit({"type": "assistant", "text": "vision ok"})
        await emit({"type": "done", "text": "vision ok", "wall_s": 0.1})

    monkeypatch.setattr(agent_app.core, "run_turn", fake_run_turn)
    client = TestClient(agent_app.app)

    resp = client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer secret", "X-Miyori-Session-Id": "custom-sess-1"},
        json={
            "model": "miyori-agent",
            "stream": True,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,BBBB"}},
                ],
            }],
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("x-accel-buffering") == "no"
    assert "vision ok" in resp.text
    assert recorded[0]["sid"] == "custom-sess-1"
    assert recorded[0]["text"] == "[image]"
    assert recorded[0]["user_content"] == [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,BBBB"}}
    ]
