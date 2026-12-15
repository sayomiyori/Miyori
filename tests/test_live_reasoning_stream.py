"""Verify live reasoning_delta streaming during model rounds and tool calls."""
from __future__ import annotations

import asyncio
import http.server
import json
import threading

import agent.core as core
import agent.store as store
import agent.tools as tools


def _start_mock_llm():
    call_idx = {"n": 0}

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):  # noqa: A002
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            call_idx["n"] += 1
            step = call_idx["n"]

            chunks: list[dict] = []
            if step == 1:
                chunks = [
                    {"choices": [{"index": 0, "delta": {"reasoning_content": "Step 1: let me inspect the workspace directory first. "}}]},
                    {"choices": [{"index": 0, "delta": {"reasoning_content": "Calling list_dir now."}}]},
                    {"choices": [{"index": 0, "delta": {"content": "Сейчас посмотрю."}}]},
                    {
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_1",
                                            "type": "function",
                                            "function": {"name": "list_dir", "arguments": '{"path": "."}'},
                                        }
                                    ]
                                },
                            }
                        ]
                    },
                    {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 25}},
                ]
            else:
                chunks = [
                    {"choices": [{"index": 0, "delta": {"reasoning_content": "Step 2: directory checked, ready to answer."}}]},
                    {"choices": [{"index": 0, "delta": {"content": "Готово, проверил."}}]},
                    {"choices": [], "usage": {"prompt_tokens": 140, "completion_tokens": 15}},
                ]

            body = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks) + "data: [DONE]\n\n"
            raw = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


def test_live_reasoning_delta_emitted_during_tool_turn(tmp_path, monkeypatch):
    srv, port = _start_mock_llm()
    try:
        monkeypatch.setattr(store, "DB", tmp_path / "miyori.db")
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "sample.txt").write_text("ok", encoding="utf-8")
        monkeypatch.setattr(core, "WORKSPACE", ws)
        monkeypatch.setattr(tools, "WORKSPACE", ws)
        monkeypatch.setattr(core, "MODEL_BASE", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(core, "MODEL_NAME", "mock-qwen")
        monkeypatch.setattr(core, "model_registry", None)
        monkeypatch.setattr(core, "_mcp_ready", True)

        sid = store.new_session("mock-qwen", owner="tester")
        events: list[dict] = []

        async def _emit(ev: dict) -> None:
            events.append(ev)

        asyncio.run(
            core.run_turn(
                sid,
                "Проверь файлы",
                _emit,
                model="mock-qwen",
                thinking=True,
                owner="tester",
            )
        )

        deltas = [e for e in events if e.get("type") == "reasoning_delta"]
        finals = [e for e in events if e.get("type") == "reasoning"]
        tool_idx = next(i for i, e in enumerate(events) if e.get("type") == "tool")
        first_delta_idx = next(i for i, e in enumerate(events) if e.get("type") == "reasoning_delta")
        last_delta_idx = max(i for i, e in enumerate(events) if e.get("type") == "reasoning_delta")

        assert len(deltas) >= 2
        assert first_delta_idx < tool_idx < last_delta_idx
        assert "Step 1:" in "".join(str(e.get("text") or "") for e in deltas)
        assert "Step 2:" in "".join(str(e.get("text") or "") for e in deltas)
        assert len(finals) == 2
        assert all(f.get("streamed") is True for f in finals)
    finally:
        srv.shutdown()
        srv.server_close()
