"""Exercise the Hub through mocked HTTP responses and an isolated history database."""
import asyncio
import json

import httpx
import pytest

from hub import app, model_tests


TARGET = {"id": "test", "base": "http://127.0.0.1:8003", "model": "demo"}
ANSWER = {"choices": [{"delta": {"content": "yes"}}]}


@pytest.fixture
def serve(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "DB", tmp_path / "bench.sqlite")
    client = httpx.AsyncClient

    def install(handler):
        def factory(*args, **kwargs):
            return client(transport=httpx.MockTransport(handler))

        monkeypatch.setattr(app, "_http_client", factory)
        monkeypatch.setattr(model_tests.httpx, "AsyncClient", factory)

    return install


def _response(events):
    data = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
    return httpx.Response(200, text=data + "data: [DONE]\n\n")


@pytest.mark.parametrize("events", [
    [],
    [{"error": {"message": "provider details"}}],
    [ANSWER, {"error": {"message": "provider details"}}],
    [ANSWER, {"type": "error"}],
    [ANSWER, {"choices": [{"finish_reason": "error", "delta": {}}]}],
    [ANSWER, {"choices": [{"error": {"message": "provider details"}}]}],
    [ANSWER, {"choices": [None]}],
    [ANSWER, {"choices": [{"delta": {"content": ["invalid"]}}]}],
])
def test_failed_stream_is_not_a_passing_benchmark_or_model_check(serve, events):
    serve(lambda req: _response(events))
    result = asyncio.run(app.bench(TARGET))
    assert not result["ok"] and result["error"]
    assert "provider details" not in result["error"]
    assert not app.history("test")[0]["ok"]
    assert app._last_run_row("test") is None
    smoke = asyncio.run(model_tests.run(TARGET["base"], "demo", ["smoke"]))
    assert smoke["summary"]["total"] == 1
    assert smoke["summary"]["passed"] == 0


@pytest.mark.parametrize("suffix,passed", [
    ("", False),
    ('data: {"error":', False),
    ('data: {"choices":[{"finish_reason":"stop","delta":{}}]}\n\n', True),
])
def test_hub_requires_a_completion_marker(serve, suffix, passed):
    serve(lambda req: httpx.Response(200, text=f"data: {json.dumps(ANSWER)}\n\n{suffix}"))
    assert asyncio.run(app.bench(TARGET))["ok"] is passed
    result = asyncio.run(model_tests.run(TARGET["base"], "demo", ["smoke"]))
    assert result["results"][0]["ok"] is passed


def test_whitespace_is_not_a_benchmark_answer(serve):
    serve(lambda req: _response([{"choices": [{"delta": {"content": "   "}}]}]))
    assert not asyncio.run(app.bench(TARGET))["ok"]


def test_usage_and_timings_survive_successful_stream(serve):
    serve(lambda req: _response([ANSWER, {"usage": {"completion_tokens": 12},
                                         "timings": {"predicted_per_second": 21.5}, "choices": []}]))
    result = asyncio.run(app.bench(TARGET))
    assert result["ok"] and result["gen_tokens"] == 12 and result["gen_tps"] == 21.5
    assert app.history("test")[0]["ok"]
    smoke = asyncio.run(model_tests.run(TARGET["base"], "demo", ["smoke"]))
    assert smoke["summary"]["passed"] == 1


@pytest.mark.parametrize("bad", [None, {"data": None}, {"data": [None]}, {"data": [{}]}, {"other": 1}, "html"])
def test_malformed_models_do_not_break_healthy_hub_cards(serve, monkeypatch, bad):
    def handle(req):
        if req.url.port == 8003:
            return httpx.Response(200, text="<html>" if bad == "html" else json.dumps(bad))
        if req.url.path == "/props":
            return httpx.Response(200, json={"default_generation_settings": None})
        return httpx.Response(200, json={"data": [{"name": "ready"}]})

    serve(handle)
    other = {"id": "other", "base": "http://127.0.0.1:8004", "kind": "llama.cpp"}
    monkeypatch.setattr(app, "TARGETS", [TARGET, other])
    monkeypatch.setattr(app, "gpu", lambda: [])
    response = asyncio.run(app.api_state(_="admin"))
    assert response.status_code == 200
    broken, healthy = json.loads(response.body)["cards"]
    assert not broken["online"] and broken["models"] == []
    assert healthy["online"] and healthy["models"] == ["ready"]
