"""ask_model: the agent consults another profile without the UI knowing.

One model name in the menu (ADR-0006); the review lane and any other catalog entry are
reachable as a tool. These tests pin the request shape and the failure paths — no
network, no engine.
"""
from __future__ import annotations

import sys
import types

import pytest

from agent import tools


class _Resp:
    status_code = 200

    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def json(self) -> dict:
        return self._payload


@pytest.fixture()
def fake_httpx(monkeypatch):
    calls: list[dict] = []

    class _Client:
        def __init__(self, timeout=None) -> None:
            self.timeout = timeout

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> bool:
            return False

        def post(self, url, json=None, headers=None):
            calls.append({"url": url, "json": json, "headers": headers})
            return _Resp({"choices": [{"message": {"content": "  looks fine  "}}],
                          "usage": {"completion_tokens": 3}})

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(Client=_Client))
    return calls


@pytest.fixture()
def catalog():
    return types.SimpleNamespace(
        base_for=lambda model: "http://127.0.0.1:9999",
        token_for=lambda model: "secret-token",
    )


def test_ask_model_posts_to_the_profile_and_returns_text(fake_httpx, catalog):
    tools.register_models(catalog)
    result = tools.call("ask_model", {"model": "qwen4-review", "prompt": "review this"})

    assert result["ok"] is True
    assert result["model"] == "qwen4-review"
    assert result["content"] == "looks fine"
    assert fake_httpx[0]["url"] == "http://127.0.0.1:9999/v1/chat/completions"
    assert fake_httpx[0]["json"]["messages"] == [{"role": "user", "content": "review this"}]
    assert fake_httpx[0]["json"]["chat_template_kwargs"] == {"enable_thinking": False}
    assert fake_httpx[0]["headers"]["authorization"] == "Bearer secret-token"


def test_unknown_profile_is_a_tool_error_not_a_crash(fake_httpx):
    def boom(model):
        raise KeyError(model)

    tools.register_models(types.SimpleNamespace(base_for=boom, token_for=lambda m: ""))
    result = tools.call("ask_model", {"model": "nope", "prompt": "x"})
    assert result["ok"] is False
    assert "unknown model" in result["error"]


def test_dead_engine_is_a_tool_error(fake_httpx, catalog):
    class _Broken:
        def __init__(self, timeout=None) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> bool:
            return False

        def post(self, *a, **kw):
            raise ConnectionError("refused")

    sys.modules["httpx"] = types.SimpleNamespace(Client=_Broken)
    tools.register_models(catalog)
    result = tools.call("ask_model", {"model": "qwen4-review", "prompt": "x"})
    assert result["ok"] is False
    assert "did not answer" in result["error"]


def test_tool_is_advertised_to_the_model():
    names = [s["function"]["name"] for s in tools.schemas()]
    assert "ask_model" in names
