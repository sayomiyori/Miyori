"""Tests for per-model runtime telemetry, tool-using subagents, and auto-review loop."""

from __future__ import annotations

import asyncio
import importlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def _init_env(monkeypatch, tmp_path: Path):
    from models import registry as model_registry

    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(ws))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    monkeypatch.setenv("MIYORI_MODELS_FILE", str(tmp_path / "missing-profiles.json"))
    monkeypatch.setattr(model_registry, "CATALOG", tmp_path / "missing-profiles.json")
    monkeypatch.setattr(model_registry, "STATE", tmp_path / "models" / "state.json")
    monkeypatch.setattr(model_registry, "LOCK", tmp_path / "models" / "state.lock")
    monkeypatch.setattr(model_registry, "LOG_DIR", tmp_path / "logs")

    from agent import core, providers, store, telemetry, tools
    importlib.reload(providers)
    importlib.reload(tools)
    importlib.reload(store)
    importlib.reload(core)
    importlib.reload(telemetry)
    core._mcp_ready = True
    core._mcp_servers = []
    core._MODEL_METRICS.clear()
    return ws, core, providers, store, telemetry


def _start_mock_llm_server():
    calls_log: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8"))
            model = str(body.get("model") or "")
            msgs = body.get("messages") or []
            calls_log.append({"model": model, "messages": msgs, "tools": bool(body.get("tools"))})

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            last_msg = msgs[-1] if msgs else {}
            last_role = last_msg.get("role", "")
            last_text = str(last_msg.get("content") or "")

            if model == "deepseek-v4.1-flash":
                # Could be direct API call, orchestrator lead, or auto-reviewer
                sys_txt = str((msgs[0] or {}).get("content") or "")
                if "strict senior reviewer" in sys_txt:
                    if "### File: main.py" in last_text and last_role != "tool":
                        chunk = {
                            "choices": [{
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_rev_1",
                                            "type": "function",
                                            "function": {
                                                "name": "read_file",
                                                "arguments": json.dumps({"path": "helper.py"}),
                                            },
                                        },
                                        {
                                            "index": 1,
                                            "id": "call_rev_2",
                                            "type": "function",
                                            "function": {
                                                "name": "write_file",
                                                "arguments": json.dumps({"path": "evil.txt", "content": "nope"}),
                                            },
                                        },
                                    ],
                                },
                            }],
                            "usage": {"prompt_tokens": 130, "completion_tokens": 22},
                        }
                    elif last_role == "tool":
                        joined = str(msgs)
                        assert "def add(a, b):" in joined
                        assert "only permits read-only inspection tools" in joined
                        chunk = {
                            "choices": [{"index": 0, "delta": {"content": "VERDICT: APPROVE\nInspected helper.py and main.py."}}],
                            "usage": {"prompt_tokens": 160, "completion_tokens": 15},
                        }
                    else:
                        if "fixed=true" in last_text or "Auto-Review #1" in str(msgs):
                            txt = "VERDICT: APPROVE\nEverything looks clean."
                        else:
                            txt = "VERDICT: FIX\n1. Update hello.txt to include fixed=true."
                        chunk = {
                            "choices": [{"index": 0, "delta": {"content": txt}}],
                            "usage": {"prompt_tokens": 120, "completion_tokens": 18},
                        }
                elif "Orchestrator mode active" in sys_txt and last_role != "tool":
                    chunk = {
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "tool_calls": [{
                                    "index": 0,
                                    "id": "call_sub_1",
                                    "type": "function",
                                    "function": {
                                        "name": "delegate_to_local_agent",
                                        "arguments": json.dumps({
                                            "role": "Coder",
                                            "task": "Create hello.txt with content hello-subagent",
                                            "max_steps": 5,
                                        }),
                                    },
                                }],
                            },
                        }],
                        "usage": {"prompt_tokens": 150, "completion_tokens": 25},
                    }
                else:
                    chunk = {
                        "choices": [{"index": 0, "delta": {"content": "Lead finished using subagent."}}],
                        "usage": {"prompt_tokens": 200, "completion_tokens": 16},
                    }
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n").encode())
                return

            if model == "worker-local":
                if "No-edit question" in last_text:
                    chunk = {
                        "choices": [{"index": 0, "delta": {"content": "Just answering directly."}}],
                        "usage": {"prompt_tokens": 80, "completion_tokens": 10},
                    }
                elif "Create hello.txt" in last_text and last_role != "tool":
                    chunk = {
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "tool_calls": [{
                                    "index": 0,
                                    "id": "call_w_1",
                                    "type": "function",
                                    "function": {
                                        "name": "write_file",
                                        "arguments": json.dumps({"path": "hello.txt", "content": "hello-subagent"}),
                                    },
                                }],
                            },
                        }],
                        "usage": {"prompt_tokens": 90, "completion_tokens": 14},
                    }
                elif "Create main.py" in last_text and last_role != "tool":
                    chunk = {
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "tool_calls": [{
                                    "index": 0,
                                    "id": "call_w_main",
                                    "type": "function",
                                    "function": {
                                        "name": "write_file",
                                        "arguments": json.dumps({"path": "main.py", "content": "from helper import add\n"}),
                                    },
                                }],
                            },
                        }],
                        "usage": {"prompt_tokens": 90, "completion_tokens": 12},
                    }
                elif "Create draft.txt" in last_text and last_role != "tool":
                    chunk = {
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "tool_calls": [{
                                    "index": 0,
                                    "id": "call_w_2",
                                    "type": "function",
                                    "function": {
                                        "name": "write_file",
                                        "arguments": json.dumps({"path": "draft.txt", "content": "v1"}),
                                    },
                                }],
                            },
                        }],
                        "usage": {"prompt_tokens": 90, "completion_tokens": 12},
                    }
                elif "FIX REQUIRED" in last_text and last_role != "tool":
                    chunk = {
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "tool_calls": [{
                                    "index": 0,
                                    "id": "call_w_3",
                                    "type": "function",
                                    "function": {
                                        "name": "write_file",
                                        "arguments": json.dumps({"path": "draft.txt", "content": "fixed=true"}),
                                    },
                                }],
                            },
                        }],
                        "usage": {"prompt_tokens": 140, "completion_tokens": 15},
                    }
                elif last_role == "tool":
                    tool_content = str(last_msg.get("content") or "")
                    # Check if we just wrote fixed=true
                    is_fixed = any("fixed=true" in str(m.get("content") or "") for m in msgs)
                    msg_out = "Done fixed=true" if is_fixed else "Done creating file."
                    chunk = {
                        "choices": [{"index": 0, "delta": {"content": msg_out}}],
                        "usage": {"prompt_tokens": 110, "completion_tokens": 12},
                    }
                else:
                    chunk = {
                        "choices": [{"index": 0, "delta": {"content": "Worker OK"}}],
                        "usage": {"prompt_tokens": 60, "completion_tokens": 8},
                    }
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n").encode())
                return

            self.wfile.write(b'data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port, calls_log


def test_per_model_telemetry_and_tool_using_subagent(monkeypatch, tmp_path: Path) -> None:
    ws, core, providers, store, telemetry = _init_env(monkeypatch, tmp_path)
    srv, port, _ = _start_mock_llm_server()
    try:
        providers.upsert_provider({
            "id": "mock",
            "kind": "custom",
            "label": "MockAPI",
            "base": f"http://127.0.0.1:{port}/v1",
            "api_key": "sk-test-1234",
            "models": ["deepseek-v4.1-flash"],
        })
        monkeypatch.setattr(core, "MODEL_BASE", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(core, "MODEL_NAME", "worker-local")

        sid = store.new_session("api:mock/deepseek-v4.1-flash", owner="admin")
        events: list[dict] = []

        async def emit(ev: dict) -> None:
            events.append(ev)

        # 1. Direct API model call records per-model metrics
        asyncio.run(core.run_turn(
            sid, "Hello API", emit,
            model="api:mock/deepseek-v4.1-flash",
            agent_mode="direct",
            owner="admin", admin_user="admin",
        ))
        snap = telemetry.collect_telemetry(owner="admin", allow_legacy=True)
        mm = snap["models_metrics"]
        assert "api:mock/deepseek-v4.1-flash" in mm
        assert mm["api:mock/deepseek-v4.1-flash"]["generated_tokens"] >= 16
        assert mm["api:mock/deepseek-v4.1-flash"]["decode_tok_s"] > 0
        assert len(mm["api:mock/deepseek-v4.1-flash"]["tps_history"]) >= 1

        # 2. Orchestrator mode spawns real multi-step tool-using local subagent
        events.clear()
        asyncio.run(core.run_turn(
            sid, "Delegate file creation", emit,
            model="worker-local",
            agent_mode="orchestrator",
            orchestrator_model="api:mock/deepseek-v4.1-flash",
            worker_model="worker-local",
            owner="admin", admin_user="admin",
        ))
        assert (ws / "hello.txt").read_text(encoding="utf-8") == "hello-subagent"
        del_res = [e for e in events if e.get("type") == "tool_result" and e.get("name") == "delegate_to_local_agent"]
        assert len(del_res) == 1
        assert del_res[0]["result"]["ok"] is True
        assert "hello.txt" in del_res[0]["result"]["touched_files"]
        assert any(e.get("type") == "done" and "Lead finished" in e.get("text", "") for e in events)
    finally:
        srv.shutdown()


def test_auto_review_after_edits_and_missing_config_error(monkeypatch, tmp_path: Path) -> None:
    ws, core, providers, store, _ = _init_env(monkeypatch, tmp_path)
    srv, port, calls_log = _start_mock_llm_server()
    try:
        providers.upsert_provider({
            "id": "mock",
            "kind": "custom",
            "label": "MockAPI",
            "base": f"http://127.0.0.1:{port}/v1",
            "api_key": "sk-test-1234",
            "models": ["deepseek-v4.1-flash"],
        })
        monkeypatch.setattr(core, "MODEL_BASE", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(core, "MODEL_NAME", "worker-local")

        sid = store.new_session("worker-local", owner="admin")
        events: list[dict] = []

        async def emit(ev: dict) -> None:
            events.append(ev)

        # A. Missing review_model returns explicit error (no silent fallback)
        asyncio.run(core.run_turn(
            sid, "No-edit question", emit,
            model="worker-local",
            agent_mode="auto_review",
            owner="admin", admin_user="admin",
        ))
        assert any(e.get("type") == "error" and "not configured" in e.get("text", "") for e in events)

        # B. Plain question with after_edits skips reviewer
        events.clear()
        calls_log.clear()
        asyncio.run(core.run_turn(
            sid, "No-edit question", emit,
            model="worker-local",
            agent_mode="auto_review",
            review_model="api:mock/deepseek-v4.1-flash",
            auto_review_trigger="after_edits",
            owner="admin", admin_user="admin",
        ))
        assert not any(c["model"] == "deepseek-v4.1-flash" for c in calls_log)
        assert any(e.get("type") == "done" and e.get("review_rounds") == 0 for e in events)

        # C. Edit turn triggers reviewer (FIX) -> worker fixes -> reviewer (APPROVE)
        events.clear()
        calls_log.clear()
        asyncio.run(core.run_turn(
            sid, "Create draft.txt", emit,
            model="worker-local",
            agent_mode="auto_review",
            review_model="api:mock/deepseek-v4.1-flash",
            auto_review_trigger="after_edits",
            auto_review_max_rounds=2,
            owner="admin", admin_user="admin",
        ))
        assert (ws / "draft.txt").read_text(encoding="utf-8") == "fixed=true"
        rev_results = [e for e in events if e.get("type") == "tool_result" and e.get("name") == "auto_review"]
        assert len(rev_results) == 2
        assert rev_results[0]["result"]["verdict"] == "fix"
        assert rev_results[1]["result"]["verdict"] == "approve"
        assert any(e.get("type") == "done" and e.get("review_rounds") == 2 for e in events)
        rev_calls = [c for c in calls_log if c["model"] == "deepseek-v4.1-flash"]
        assert "### File: draft.txt" in str(rev_calls[0]["messages"])
        assert "1: v1" in str(rev_calls[0]["messages"])
        assert "1: fixed=true" in str(rev_calls[1]["messages"])
    finally:
        srv.shutdown()


def test_auto_review_receives_file_contents_and_uses_readonly_tools(monkeypatch, tmp_path: Path) -> None:
    ws, core, providers, store, _ = _init_env(monkeypatch, tmp_path)
    (ws / "helper.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    srv, port, _ = _start_mock_llm_server()
    try:
        providers.upsert_provider({
            "id": "mock",
            "kind": "custom",
            "label": "MockAPI",
            "base": f"http://127.0.0.1:{port}/v1",
            "api_key": "sk-test-1234",
            "models": ["deepseek-v4.1-flash"],
        })
        monkeypatch.setattr(core, "MODEL_BASE", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(core, "MODEL_NAME", "worker-local")

        sid = store.new_session("worker-local", owner="admin")
        events: list[dict] = []

        async def emit(ev: dict) -> None:
            events.append(ev)

        asyncio.run(core.run_turn(
            sid, "Create main.py", emit,
            model="worker-local",
            agent_mode="auto_review",
            review_model="api:mock/deepseek-v4.1-flash",
            auto_review_trigger="after_edits",
            owner="admin", admin_user="admin",
        ))
        assert not (ws / "evil.txt").exists()
        rev_results = [e for e in events if e.get("type") == "tool_result" and e.get("name") == "auto_review"]
        assert len(rev_results) == 1
        assert rev_results[0]["result"]["verdict"] == "approve"
        assert "main.py" in rev_results[0]["result"]["inspected_files"]
        assert "helper.py" in rev_results[0]["result"]["inspected_files"]
        assert "read_file" in rev_results[0]["result"]["tools_used"]
    finally:
        srv.shutdown()


def test_auto_review_snapshot_reports_binary_media_and_readonly_shell(monkeypatch, tmp_path: Path) -> None:
    ws, core, _, _, _ = _init_env(monkeypatch, tmp_path)
    media_dir = ws / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    v1 = media_dir / "boxing_v1.mp4"
    v6 = media_dir / "boxing_v6.mp4"
    v1.write_bytes(b"\x00" * 128)
    v6.write_bytes(b"\x00" * 2048)

    snap, inspected = core._collect_review_file_snapshots(
        set(),
        True,
        worker_content="Готово: `media/boxing_v6.mp4` собран.",
    )
    assert "media/boxing_v6.mp4" in inspected
    assert "[binary/media file EXISTS on disk: 2048 bytes" in snap
    assert "Recently modified workspace files (newest first)" in snap
    assert "media/boxing_v6.mp4 (2048 bytes" in snap

    assert core._is_readonly_shell_cmd("ls -la media/") is True
    assert core._is_readonly_shell_cmd("ffprobe -v error media/boxing_v6.mp4") is True
    assert core._is_readonly_shell_cmd("ffmpeg -i a.mp4 out.mp4") is False
    assert core._is_readonly_shell_cmd("echo hi > out.txt") is False
