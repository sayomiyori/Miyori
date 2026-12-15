"""Tests for T-3.6 review lane routing (`ask_model` + `providers.py`) and Rough Edge #4 (`v1_chat` usage)."""
from __future__ import annotations

import importlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from fastapi.testclient import TestClient

from models import registry as model_registry


def _setup_app(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))

    from agent import app as agent_app, core, providers, store, tools

    importlib.reload(providers)
    importlib.reload(tools)
    importlib.reload(store)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return agent_app, core, providers, store, tools


def _start_mock_server():
    captured: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", "replace")
            captured.append(
                {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": json.loads(raw) if raw else {},
                }
            )
            if self.path.endswith("/messages"):
                payload = {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Anthropic review LGTM"}],
                    "usage": {"input_tokens": 11, "output_tokens": 7},
                }
            else:
                payload = {
                    "id": "cmpl_1",
                    "object": "chat.completion",
                    "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": "OpenAI review LGTM"}}
                    ],
                    "usage": {"prompt_tokens": 9, "completion_tokens": 5, "total_tokens": 14},
                }
            blob = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(blob)))
            self.end_headers()
            self.wfile.write(blob)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, f"http://127.0.0.1:{srv.server_port}", captured


def test_review_lane_explicit_error_rbac_and_routing(monkeypatch, tmp_path):
    agent_app, _, providers, _, tools = _setup_app(monkeypatch, tmp_path)
    tools.register_models(model_registry)

    # Without review model configured, never silently fall back to qwen4-35b-a3b
    res_unconf = tools.call("ask_model", {"model": "review", "prompt": "check diff"})
    assert res_unconf["ok"] is False
    assert "not configured" in res_unconf["error"].lower()

    res_legacy_unconf = tools.call("ask_model", {"model": "qwen4-review", "prompt": "check diff"})
    assert res_legacy_unconf["ok"] is False
    assert "not configured" in res_legacy_unconf["error"].lower()

    srv, base_url, captured = _start_mock_server()
    try:
        hdr = {"X-Miyori-Request": "1"}
        admin = TestClient(agent_app.app)
        assert admin.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"}).status_code == 200
        assert admin.post("/api/users", headers=hdr, json={"username": "dev", "password": "dev-pass-1"}).status_code == 200

        member = TestClient(agent_app.app)
        assert member.post("/api/auth/login", headers=hdr, json={"username": "dev", "password": "dev-pass-1"}).status_code == 200
        assert member.post("/api/providers/review", headers=hdr, json={"model": "api:rev/gpt-5.4"}).status_code == 403

        r_oai = admin.post(
            "/api/providers",
            headers=hdr,
            json={
                "id": "rev-oai",
                "kind": "openai",
                "label": "OpenAI Review",
                "base": f"{base_url}/v1",
                "protocol": "openai",
                "api_key": "sk-test-oai",
                "models": ["gpt-5.4"],
            },
        )
        assert r_oai.status_code == 200

        r_ant = admin.post(
            "/api/providers",
            headers=hdr,
            json={
                "id": "rev-ant",
                "kind": "anthropic",
                "label": "Anthropic Review",
                "base": f"{base_url}/v1",
                "protocol": "anthropic",
                "api_key": "sk-ant-test",
                "models": ["claude-sonnet-4-6"],
            },
        )
        assert r_ant.status_code == 200

        assert admin.post("/api/providers/review", headers=hdr, json={"model": "api:rev-oai/gpt-5.4"}).status_code == 200
        assert admin.get("/api/providers").json()["review_model"] == "api:rev-oai/gpt-5.4"
        cards = {c["id"]: c for c in providers.as_model_cards()}
        assert "review" in cards["api:rev-oai/gpt-5.4"]["roles"]

        res_oai = tools.call("ask_model", {"model": "review", "prompt": "review python patch", "max_tokens": 256})
        assert res_oai["ok"] is True
        assert res_oai["content"] == "OpenAI review LGTM"
        assert res_oai["usage"]["total_tokens"] == 14
        assert captured[-1]["path"] == "/v1/chat/completions"

        res_ant = tools.call(
            "ask_model",
            {"model": "api:rev-ant/claude-sonnet-4-6", "prompt": "audit auth", "max_tokens": 256},
        )
        assert res_ant["ok"] is True
        assert res_ant["content"] == "Anthropic review LGTM"
        assert res_ant["usage"] == {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
        assert captured[-1]["path"] == "/v1/messages"
        assert captured[-1]["headers"]["x-api-key"] == "sk-ant-test"

        # Exceeding context_max triggers explicit context_exceeds_model_limit before HTTP request
        before_calls = len(captured)
        huge_prompt = "x" * 700000
        res_huge = tools.call("ask_model", {"model": "api:rev-ant/claude-sonnet-4-6", "prompt": huge_prompt})
        assert res_huge["ok"] is False
        assert "context_exceeds_model_limit" in res_huge["error"]
        assert len(captured) == before_calls

        # Local catalog path enforces models_module.assert_fits before HTTP request
        monkeypatch.setattr(model_registry, "base_for", lambda m: f"{base_url}")
        monkeypatch.setattr(model_registry, "token_for", lambda m: "")
        monkeypatch.setattr(model_registry, "online", lambda m: True)

        def _reject_fit(m, pt, mt):
            raise model_registry.RegistryError(f"context_exceeds_model_limit: {pt} > 524288")

        monkeypatch.setattr(model_registry, "assert_fits", _reject_fit)
        res_local_fit = tools.call("ask_model", {"model": "qwen4-35b-a3b", "prompt": "hello"})
        assert res_local_fit["ok"] is False
        assert "context_exceeds_model_limit" in res_local_fit["error"]
        assert len(captured) == before_calls
    finally:
        srv.shutdown()
        srv.server_close()


def test_v1_chat_completions_usage_and_stream_options(monkeypatch, tmp_path):
    agent_app, core, _, _, _ = _setup_app(monkeypatch, tmp_path)

    async def fake_run_turn(session_id, text, emit, model, history=None, **kwargs):
        await emit({"type": "assistant", "text": "Ready."})
        await emit(
            {
                "type": "done",
                "text": "Ready.",
                "wall_s": 0.25,
                "tok_s": 120.0,
                "usage": {"prompt_tokens": 42, "completion_tokens": 8, "total_tokens": 50},
            }
        )

    monkeypatch.setattr(core, "run_turn", fake_run_turn)

    cli = TestClient(agent_app.app)
    headers = {"Authorization": "Bearer admin-pass-123"}

    # Non-stream returns usage object
    r_sync = cli.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "miyori-agent", "messages": [{"role": "user", "content": "hi"}], "stream": False},
    )
    assert r_sync.status_code == 200
    body_sync = r_sync.json()
    assert body_sync["choices"][0]["message"]["content"] == "Ready."
    assert body_sync["usage"] == {"prompt_tokens": 42, "completion_tokens": 8, "total_tokens": 50}

    # Stream with include_usage emits choices=[] chunk with usage before [DONE]
    r_stream = cli.post(
        "/v1/chat/completions",
        headers=headers,
        json={
            "model": "miyori-agent",
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
            "stream_options": {"include_usage": True},
        },
    )
    assert r_stream.status_code == 200
    data_lines = [
        line[6:].strip()
        for line in r_stream.text.splitlines()
        if line.startswith("data: ")
    ]
    assert data_lines[-1] == "[DONE]"
    usage_chunk = json.loads(data_lines[-2])
    assert usage_chunk["choices"] == []
    assert usage_chunk["usage"] == {"prompt_tokens": 42, "completion_tokens": 8, "total_tokens": 50}


def test_provider_presets_include_opencode_and_popular_apis():
    from agent import providers

    for key in ("opencode", "opencode-go", "openai", "anthropic", "gemini", "openrouter", "deepseek", "groq", "xai", "mistral", "together", "fireworks", "perplexity", "qwen", "zhipu", "ollama", "custom"):
        assert key in providers.PROVIDER_PRESETS
    assert providers.PROVIDER_PRESETS["opencode"]["base"] == "https://opencode.ai/zen/v1"
    assert providers.openai_chat_url("https://opencode.ai/zen/v1") == "https://opencode.ai/zen/v1/chat/completions"
    assert providers.openai_chat_url("https://open.bigmodel.cn/api/paas/v4") == "https://open.bigmodel.cn/api/paas/v4/chat/completions"
    assert providers.openai_chat_url("https://api.perplexity.ai") == "https://api.perplexity.ai/chat/completions"
