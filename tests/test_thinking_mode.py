"""Tests for per-model thinking_mode classification and request propagation."""
from __future__ import annotations

import asyncio
import importlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent import providers
from models import registry


def test_registry_infer_thinking_mode_and_status(monkeypatch, tmp_path: Path) -> None:
    cat_path = tmp_path / "profiles.json"
    cat_path.write_text(
        json.dumps({
            "policy": {"evict": True, "reserve_mib": 1024, "boot_timeout": 5},
            "roles": {"agent": "qwen4-35b-a3b"},
            "profiles": {
                "muse-glimmer-1.5-30b": {"label": "Muse Glimmer 1.5 30B", "backend": "llamacpp", "gpus": [0], "port": 8050},
                "nemochonk-nano-95b": {"label": "NemoChonk-Nano-95B", "backend": "llamacpp", "gpus": [0], "port": 8054},
                "qwen4-35b-a3b": {"label": "Qwen4-35B-A3B", "backend": "seppia", "gpus": [0], "port": 8003},
                "qwen3.5-9b-vllm": {"label": "Qwen3.5-9B", "backend": "vllm", "gpus": [0], "port": 8043},
                "gemma-4-26b-a4b": {"label": "Gemma 4 26B-A4B", "backend": "llamacpp", "gpus": [0], "port": 8051},
                "qwen3.8-27b": {"label": "Qwen3.8-27B", "backend": "llamacpp", "gpus": [0], "port": 8053},
                "glm-5.3-flash": {"label": "GLM-5.3-Flash", "backend": "llamacpp", "gpus": [0], "port": 8056},
                "deepseek-v4.1-flash-1214": {"label": "DeepSeek-V4.1-Flash", "backend": "llamacpp", "gpus": [0], "port": 8057},
                "inkling-2-mini": {"label": "Inkling 2 Mini", "backend": "llamacpp", "gpus": [0], "port": 8052},
                "comfyui": {"label": "Media Router", "backend": "external", "base": "http://127.0.0.1:8180", "context": {"default": 0, "max": 0}},
                "qwen3-asr": {"label": "Qwen3-ASR", "backend": "external", "group": "voice", "base": "http://127.0.0.1:8190", "context": {"default": 0, "max": 0}},
                "qwen3-tts": {"label": "Qwen3-TTS", "backend": "external", "group": "voice", "base": "http://127.0.0.1:8191", "context": {"default": 0, "max": 0}},
                "custom-forced": {"label": "Custom", "backend": "llamacpp", "gpus": [0], "port": 8060, "thinking_mode": "always"},
                "custom-none": {"label": "Custom None", "backend": "llamacpp", "gpus": [0], "port": 8061, "thinking_mode": "none"},
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_path)
    monkeypatch.setattr(registry, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")
    monkeypatch.setattr(registry, "gpus", lambda: [])
    monkeypatch.setattr(registry, "online", lambda _mid: False)

    by_id = {m["id"]: m for m in registry.status()["models"]}
    assert by_id["muse-glimmer-1.5-30b"]["thinking_mode"] == "always"
    assert by_id["nemochonk-nano-95b"]["thinking_mode"] == "always"
    for tid in (
        "qwen4-35b-a3b",
        "qwen3.5-9b-vllm",
        "gemma-4-26b-a4b",
        "qwen3.8-27b",
        "glm-5.3-flash",
        "deepseek-v4.1-flash-1214",
        "inkling-2-mini",
    ):
        assert by_id[tid]["thinking_mode"] == "toggle", f"{tid} should be toggle"
    for nid in ("comfyui", "qwen3-asr", "qwen3-tts"):
        assert by_id[nid]["thinking_mode"] == "none", f"{nid} should be none"
    assert by_id["custom-forced"]["thinking_mode"] == "always"
    assert by_id["custom-none"]["thinking_mode"] == "none"


def test_providers_as_model_cards_thinking_mode(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    providers.upsert_provider({
        "id": "opencode-go",
        "kind": "custom",
        "label": "OpenCode Go",
        "base": "https://opencode.ai/zen/go/v1",
        "api_key": "sk-test-1234",
        "models": [
            "deepseek-v4.1-flash",
            "glm-5.3-flash",
            "glm-5.4",
            "deepseek-v4-pro",
            "glm-5.3",
            "deepseek-r1",
            "o3-mini",
            "kimi-k2-thinking",
            "gpt-4o",
        ],
    })
    by_id = {c["id"]: c["thinking_mode"] for c in providers.as_model_cards()}
    for tid in ("deepseek-v4.1-flash", "glm-5.3-flash", "glm-5.4", "deepseek-v4-pro", "glm-5.3"):
        assert by_id[f"api:opencode-go/{tid}"] == "toggle"
    for aid in ("deepseek-r1", "o3-mini", "kimi-k2-thinking"):
        assert by_id[f"api:opencode-go/{aid}"] == "always"
    assert by_id["api:opencode-go/gpt-4o"] == "none"


def test_chat_stream_thinking_mode_propagation(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    monkeypatch.delenv("MIYORI_CHAT_TEMPLATE_KWARGS", raising=False)

    from agent import core
    importlib.reload(core)

    cat_path = tmp_path / "profiles.json"
    cat_path.write_text(
        json.dumps({
            "policy": {"evict": True, "reserve_mib": 1024, "boot_timeout": 5},
            "roles": {"agent": "qwen4-35b-a3b"},
            "profiles": {
                "muse-glimmer-1.5-30b": {"label": "Muse Glimmer", "backend": "llamacpp", "gpus": [0], "port": 8050},
                "qwen4-35b-a3b": {"label": "Qwen4", "backend": "seppia", "gpus": [0], "port": 8003},
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_path)
    monkeypatch.setattr(core, "model_registry", registry)

    seen_bodies: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or "0")
            seen_bodies.append(json.loads(self.rfile.read(ln).decode("utf-8")))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            chunk = {"choices": [{"index": 0, "delta": {"content": "ok"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 1}}
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n").encode())

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1) API toggleable model with thinking=False -> reasoning_effort="none"
        asyncio.run(core._chat_stream(
            [{"role": "user", "content": "hi"}], [], base + "/v1", "deepseek-v4.1-flash",
            thinking=False, effort="high", protocol="openai", record_model_id="api:opencode-go/deepseek-v4.1-flash",
        ))
        assert seen_bodies[-1].get("reasoning_effort") == "none"

        # 2) API toggleable model with thinking=True, effort="high" -> reasoning_effort="high"
        asyncio.run(core._chat_stream(
            [{"role": "user", "content": "hi"}], [], base + "/v1", "deepseek-v4.1-flash",
            thinking=True, effort="high", protocol="openai", record_model_id="api:opencode-go/deepseek-v4.1-flash",
        ))
        assert seen_bodies[-1].get("reasoning_effort") == "high"

        # 3) Local always-thinking model with thinking=False -> must NOT send enable_thinking=False
        asyncio.run(core._chat_stream(
            [{"role": "user", "content": "hi"}], [], base, "muse-glimmer-1.5-30b",
            thinking=False, effort="high", protocol="local", record_model_id="muse-glimmer-1.5-30b",
        ))
        ctk_always = seen_bodies[-1].get("chat_template_kwargs") or {}
        assert "enable_thinking" not in ctk_always

        # 4) Local toggleable model with thinking=False / True -> sends enable_thinking accordingly
        asyncio.run(core._chat_stream(
            [{"role": "user", "content": "hi"}], [], base, "qwen4-35b-a3b",
            thinking=False, effort="low", protocol="local", record_model_id="qwen4-35b-a3b",
        ))
        assert seen_bodies[-1]["chat_template_kwargs"]["enable_thinking"] is False

        asyncio.run(core._chat_stream(
            [{"role": "user", "content": "hi"}], [], base, "qwen4-35b-a3b",
            thinking=True, effort="low", protocol="local", record_model_id="qwen4-35b-a3b",
        ))
        assert seen_bodies[-1]["chat_template_kwargs"]["enable_thinking"] is True

        # 5) Local always-thinking mapped reasoning_effort
        asyncio.run(core._chat_stream(
            [{"role": "user", "content": "hi"}], [], base, "muse-glimmer-1.5-30b",
            thinking=True, effort="max", protocol="local", record_model_id="muse-glimmer-1.5-30b",
        ))
        assert seen_bodies[-1]["chat_template_kwargs"]["reasoning_effort"] == "xhigh"
        assert "enable_thinking" not in seen_bodies[-1]["chat_template_kwargs"]

        asyncio.run(core._chat_stream(
            [{"role": "user", "content": "hi"}], [], base, "muse-glimmer-1.5-30b",
            thinking=True, effort="low", protocol="local", record_model_id="muse-glimmer-1.5-30b",
        ))
        assert seen_bodies[-1]["chat_template_kwargs"]["reasoning_effort"] == "low"

        asyncio.run(core._chat_stream(
            [{"role": "user", "content": "hi"}], [], base, "nemochonk-nano-95b",
            thinking=True, effort="medium", protocol="local", record_model_id="nemochonk-nano-95b",
        ))
        assert seen_bodies[-1]["chat_template_kwargs"]["reasoning_effort"] == "high"
    finally:
        srv.shutdown()


def test_live_assistant_delta_inline_think_and_truncated_recovery(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))

    from agent import core, store
    importlib.reload(store)
    importlib.reload(core)
    core._mcp_ready = True
    core._mcp_servers = []

    req_count = [0]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8"))
            req_count[0] += 1
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            model = body.get("model")
            if model == "inline-think-model":
                # Split <think> and </think> across chunk boundaries.
                chunks = ["<thi", "nk>plan step", "</thi", "nk>\nHello ", "world!"]
                for piece in chunks:
                    ev = {"choices": [{"index": 0, "delta": {"content": piece}}]}
                    self.wfile.write(("data: " + json.dumps(ev) + "\n\n").encode())
                self.wfile.write(("data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 6}}) + "\n\ndata: [DONE]\n\n").encode())
            else:
                # Truncated recovery: round 1 emits only reasoning, round 2 emits final content.
                if req_count[0] == 1:
                    ev = {"choices": [{"index": 0, "delta": {"reasoning_content": "exhausted thinking..."}}], "usage": {"prompt_tokens": 10, "completion_tokens": 2048}}
                else:
                    ev = {"choices": [{"index": 0, "delta": {"content": "Recovered final code"}}], "usage": {"prompt_tokens": 20, "completion_tokens": 12}}
                self.wfile.write(("data: " + json.dumps(ev) + "\n\ndata: [DONE]\n\n").encode())

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    monkeypatch.setattr(core, "model_registry", None)
    monkeypatch.setattr(core, "MODEL_BASE", base)
    try:
        # 1) Inline <think> split + live assistant_delta
        r_chunks: list[str] = []
        c_chunks: list[str] = []

        async def _on_r(s: str) -> None:
            r_chunks.append(s)

        async def _on_c(s: str) -> None:
            c_chunks.append(s)

        full_c, full_r, _calls, _usage = asyncio.run(core._chat_stream(
            [{"role": "user", "content": "hi"}], [], base, "inline-think-model",
            thinking=True, protocol="local", on_reasoning=_on_r, on_content=_on_c,
        ))
        assert full_r == "plan step"
        assert full_c == "Hello world!"
        assert "".join(r_chunks) == "plan step"
        assert "".join(c_chunks) == "Hello world!"

        # 2) run_turn truncated-in-thinking recovery + streamed assistant_delta event
        req_count[0] = 0
        sid = store.new_session("muse-glimmer-1.5-30b")
        events: list[dict] = []

        async def emit(ev: dict) -> None:
            events.append(ev)

        asyncio.run(core.run_turn(sid, "Solve it", emit, model="muse-glimmer-1.5-30b", effort="low"))
        assert req_count[0] == 2
        deltas = "".join(e["text"] for e in events if e.get("type") == "assistant_delta")
        assert deltas == "Recovered final code"
        asst_ev = [e for e in events if e.get("type") == "assistant"][-1]
        assert asst_ev["text"] == "Recovered final code"
        assert asst_ev["streamed"] is True
        done_ev = [e for e in events if e.get("type") == "done"][-1]
        assert "Recovered final code" in done_ev["text"]
    finally:
        srv.shutdown()


def test_chat_stream_emits_on_tool_prepare_for_chunked_tool_calls(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))

    from agent import core
    importlib.reload(core)
    monkeypatch.setattr(core, "model_registry", None)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or "0")
            self.rfile.read(ln)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            chunks = [
                {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "write_file", "arguments": ""}}]}}]},
                {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"path\":\"a.py\","}}]}}]},
                {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"content\":\"x=1\"}"}}]}}]},
            ]
            for ev in chunks:
                self.wfile.write(("data: " + json.dumps(ev) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        prepared: list[str] = []

        async def _on_prep(name: str) -> None:
            prepared.append(name)

        _c, _r, calls, _u = asyncio.run(core._chat_stream(
            [{"role": "user", "content": "write file"}], [], base, "qwen4-35b-a3b",
            thinking=False, protocol="local", on_tool_prepare=_on_prep,
        ))
        assert prepared == ["write_file"]
        assert len(calls) == 1
        assert calls[0]["function"]["name"] == "write_file"
    finally:
        srv.shutdown()
