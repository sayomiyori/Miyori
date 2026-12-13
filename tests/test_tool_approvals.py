"""Interactive per-tool approval flow tests (T-3.1)."""
from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import core as agent_core
from agent import store as agent_store


def _setup_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    db_path = tmp_path / "sessions.sqlite"
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(db_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(ws))
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setattr(agent_store, "DB", db_path)
    monkeypatch.setattr(agent_core, "WORKSPACE", ws)
    monkeypatch.setattr(agent_core, "AGENTS_MD", ws / "AGENTS.md")
    monkeypatch.setattr(agent_app, "PASS", "admin-pass-123")
    monkeypatch.setattr(agent_app, "USER", "admin")
    monkeypatch.setattr(agent_core, "AUTO_START", False)
    agent_core._active_turns.clear()
    agent_core._pending_approvals.clear()


def _headers() -> dict[str, str]:
    return {"X-Miyori-Request": "1"}


def _start_tool_then_done_llm(tool_name: str, tool_args: dict, final_text: str = "finished"):
    state = {"calls": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            _ = self.rfile.read(length)
            state["calls"] += 1
            call_num = state["calls"]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if call_num == 1:
                tc = {
                    "index": 0,
                    "id": "call_http_01",
                    "type": "function",
                    "function": {"name": tool_name, "arguments": json.dumps(tool_args)},
                }
                chunk = json.dumps({"choices": [{"delta": {"tool_calls": [tc]}}]})
            else:
                chunk = json.dumps({"choices": [{"delta": {"content": final_text}}]})
            self.wfile.write(f"data: {chunk}\n\n".encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1], state


def test_classify_tool_risk_and_arg_redaction() -> None:
    assert agent_core.classify_tool_risk("read_file") == "read"
    assert agent_core.classify_tool_risk("list_dir") == "read"
    assert agent_core.classify_tool_risk("grep") == "read"
    assert agent_core.classify_tool_risk("web_search") == "read"
    assert agent_core.classify_tool_risk("gpu_status") == "read"
    assert agent_core.classify_tool_risk("skill_list") == "read"
    assert agent_core.classify_tool_risk("skill_read") == "read"
    assert agent_core.classify_tool_risk("mcp__db__list_tables") == "read"
    assert agent_core.classify_tool_risk("mcp__sys__get_info") == "read"
    assert agent_core.classify_tool_risk("mcp__sys__output_get") == "read"

    assert agent_core.classify_tool_risk("write_file") == "write"
    assert agent_core.classify_tool_risk("edit_file") == "write"
    assert agent_core.classify_tool_risk("ctx_index") == "write"
    assert agent_core.classify_tool_risk("mcp__notes__custom_op") == "write"
    assert agent_core.classify_tool_risk("skill_mutate") == "write"
    assert agent_core.classify_tool_risk("unknown_new_tool") == "write"

    assert agent_core.classify_tool_risk("shell") == "dangerous"
    assert agent_core.classify_tool_risk("model_switch") == "dangerous"
    assert agent_core.classify_tool_risk("model_stop") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__shell__list_env") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__shell__cmd") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__ssh__exec_cmd") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__admin__eval_query") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__git__reset_status") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__config__set_status") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__doc__spread_edit") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__fs__rename_thread") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__comfy__gen_image") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__comfy__upscale_image") == "dangerous"
    assert agent_core.classify_tool_risk("mcp__github__delete_branch") == "dangerous"

    preview = agent_core._preview_tool_args({
        "cmd": "curl -H 'Authorization: Bearer secret-inline-123' https://alice:pw99@example.com/hook",
        "token": "secret-token-value",
        "tags": {"alpha"},
        "deep": {"a": {"b": {"c": {"d": {"e": "too-deep"}}}}},
        "long": "x" * 600,
    })
    assert len(preview) <= 500
    assert "secret-token-value" not in preview
    assert "secret-inline-123" not in preview
    assert "pw99" not in preview
    assert '"token": "***"' in preview


def test_patch_session_updates_title_and_tone_regression(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    sid = agent_store.new_session("mock-llm", owner="admin")
    with TestClient(agent_app.app) as cli:
        r = cli.patch(
            f"/api/sessions/{sid}",
            auth=("admin", "admin-pass-123"),
            headers=_headers(),
            json={"title": "Renamed", "tone": "concise"},
        )
        assert r.status_code == 200
        sess = r.json()["session"]
        assert sess["title"] == "Renamed"
        assert sess["tone"] == "concise"


def test_ask_mode_read_skip_approve_and_deny(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(agent_core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

    called_tools: list[str] = []
    monkeypatch.setattr(agent_core.tools, "call", lambda name, args: called_tools.append(name) or {"ok": True, "tool": name})

    async def scenario_approve() -> None:
        step = {"n": 0}

        async def fake_chat(messages, schema, base, name, token="", **kwargs):
            step["n"] += 1
            if step["n"] == 1:
                return "", "", [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"a.txt"}'}}], {}
            if step["n"] == 2:
                return "", "", [{"id": "c2", "type": "function", "function": {"name": "write_file", "arguments": '{"path":"b.txt","content":"hi"}'}}], {}
            return "all done", "", [], {}

        monkeypatch.setattr(agent_core, "_chat_stream", fake_chat)
        sid = agent_store.new_session("mock-llm", owner="admin")
        events: list[dict] = []

        async def emit(ev: dict) -> None:
            events.append(ev)
            if ev.get("type") == "approval_required":
                code, res = agent_core.resolve_approval(ev["id"], "approve", owner="admin", allow_legacy=True)
                assert code == 200 and res["decision"] == "approve"

        await agent_core.run_turn(sid, "read then write", emit, "mock-llm", owner="admin", permission_mode="ask")
        req_events = [e for e in events if e.get("type") == "approval_required"]
        assert len(req_events) == 1
        assert req_events[0]["tool"] == "write_file"
        assert req_events[0]["risk"] == "write"
        assert called_tools == ["read_file", "write_file"]
        assert agent_core._pending_approvals == {}

    asyncio.run(scenario_approve())

    called_tools.clear()

    async def scenario_deny() -> None:
        step = {"n": 0}

        async def fake_chat(messages, schema, base, name, token="", **kwargs):
            step["n"] += 1
            if step["n"] == 1:
                return "", "", [{"id": "c3", "type": "function", "function": {"name": "shell", "arguments": '{"command":"rm -rf /tmp/x"}'}}], {}
            return "skipped shell", "", [], {}

        monkeypatch.setattr(agent_core, "_chat_stream", fake_chat)
        sid = agent_store.new_session("mock-llm", owner="admin")
        events: list[dict] = []

        async def emit(ev: dict) -> None:
            events.append(ev)
            if ev.get("type") == "approval_required":
                code, _ = agent_core.resolve_approval(ev["id"], "deny", owner="admin", allow_legacy=True, reason="too risky")
                assert code == 200

        await agent_core.run_turn(sid, "run shell", emit, "mock-llm", owner="admin", permission_mode="ask")
        assert called_tools == []
        res_ev = [e for e in events if e.get("type") == "tool_result"][0]
        assert res_ev["result"]["ok"] is False
        assert "too risky" in res_ev["result"]["error"]

    asyncio.run(scenario_deny())


def test_ask_mode_timeout_emit_failure_and_cancel_races(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(agent_core, "APPROVAL_TIMEOUT", 0.12)
    monkeypatch.setattr(agent_core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

    called: list[str] = []
    monkeypatch.setattr(agent_core.tools, "call", lambda n, a: called.append(n) or {"ok": True})

    # If emit("approval_required") raises, _pending_approvals must not leak.
    async def emit_fail_case() -> None:
        async def bad_emit(_ev: dict) -> None:
            raise RuntimeError("stream closed")

        with pytest.raises(RuntimeError):
            await agent_core.request_tool_approval(
                bad_emit,
                turn_id="t_fail",
                session_id="s_fail",
                owner="admin",
                tool_name="shell",
                args={"command": "id"},
                risk="dangerous",
                cancel_event=asyncio.Event(),
            )
        assert agent_core._pending_approvals == {}

    asyncio.run(emit_fail_case())

    # Cancel during approval_resolved emission must NOT invoke tools.call.
    async def race_after_resolved_case() -> None:
        cancel_ev = asyncio.Event()

        async def racing_emit(ev: dict) -> None:
            if ev.get("type") == "approval_required":
                agent_core.resolve_approval(ev["id"], "approve", owner="admin", allow_legacy=True)
            elif ev.get("type") == "approval_resolved":
                cancel_ev.set()

        with pytest.raises(asyncio.CancelledError):
            await agent_core.request_tool_approval(
                racing_emit,
                turn_id="t_race",
                session_id="s_race",
                owner="admin",
                tool_name="write_file",
                args={"path": "x"},
                risk="write",
                cancel_event=cancel_ev,
            )
        assert agent_core._pending_approvals == {}

    asyncio.run(race_after_resolved_case())

    async def timeout_case() -> None:
        step = {"n": 0}

        async def fake_chat(messages, schema, base, name, token="", **kwargs):
            step["n"] += 1
            if step["n"] == 1:
                return "", "", [{"id": "ct", "type": "function", "function": {"name": "write_file", "arguments": '{"path":"x"}'}}], {}
            return "done", "", [], {}

        monkeypatch.setattr(agent_core, "_chat_stream", fake_chat)
        sid = agent_store.new_session("mock-llm", owner="admin")
        events: list[dict] = []

        async def emit(ev: dict) -> None:
            events.append(ev)

        await agent_core.run_turn(sid, "timeout test", emit, "mock-llm", owner="admin", permission_mode="ask")
        assert called == []
        tr = [e for e in events if e.get("type") == "tool_result"][0]
        assert tr["result"]["ok"] is False
        assert "timed out" in tr["result"]["error"]
        assert agent_core._pending_approvals == {}

    asyncio.run(timeout_case())

    async def cancel_case() -> None:
        monkeypatch.setattr(agent_core, "APPROVAL_TIMEOUT", 30.0)
        tid = "turn_apr_cancel_01"

        async def fake_chat(messages, schema, base, name, token="", **kwargs):
            return "", "", [{"id": "cc", "type": "function", "function": {"name": "shell", "arguments": '{"command":"sleep 10"}'}}], {}

        monkeypatch.setattr(agent_core, "_chat_stream", fake_chat)
        sid = agent_store.new_session("mock-llm", owner="admin")
        waiting = asyncio.Event()

        async def emit(ev: dict) -> None:
            if ev.get("type") == "approval_required":
                waiting.set()

        task = asyncio.create_task(
            agent_core.run_turn(sid, "cancel approval", emit, "mock-llm", owner="admin", turn_id=tid, permission_mode="ask")
        )
        await waiting.wait()
        agent_core.cancel_turn(tid, owner="admin", allow_legacy=True)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2.0)
        assert agent_core._pending_approvals == {}
        assert called == []

    asyncio.run(cancel_case())


def test_http_sse_approval_e2e_approve_and_cancel(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    srv, port, _ = _start_tool_then_done_llm("write_file", {"path": "out.txt", "content": "ok"}, final_text="wrote out.txt")
    monkeypatch.setattr(agent_core, "model_registry", None)
    monkeypatch.setattr(agent_core, "MODEL_BASE", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(agent_core, "MODEL_NAME", "mock-llm")

    executed: list[str] = []
    monkeypatch.setattr(agent_core.tools, "call", lambda n, a: executed.append(n) or {"ok": True})

    try:
        with TestClient(agent_app.app) as cli:
            other_sid = agent_store.new_session("mock-llm", owner="admin")
            chat_sid_box = {"sid": "", "apr_id": ""}
            stream_chunks: list[str] = []

            def run_stream() -> None:
                with cli.stream(
                    "POST",
                    "/api/chat",
                    auth=("admin", "admin-pass-123"),
                    headers=_headers(),
                    json={"text": "write out.txt", "permission_mode": "ask"},
                ) as resp:
                    assert resp.status_code == 200
                    for line in resp.iter_lines():
                        if not line:
                            continue
                        stream_chunks.append(line)
                        if line.startswith("data:") and '"type": "session"' in line:
                            chat_sid_box["sid"] = json.loads(line[5:].strip())["id"]

            t = threading.Thread(target=run_stream, daemon=True)
            t.start()

            deadline = time.monotonic() + 5.0
            pending_rows: list[dict] = []
            while time.monotonic() < deadline:
                if chat_sid_box["sid"]:
                    assert cli.get(
                        f"/api/approvals?session_id={other_sid}",
                        auth=("admin", "admin-pass-123"),
                    ).json()["approvals"] == []
                    pending_rows = cli.get(
                        f"/api/approvals?session_id={chat_sid_box['sid']}",
                        auth=("admin", "admin-pass-123"),
                    ).json()["approvals"]
                    if pending_rows:
                        break
                time.sleep(0.05)

            assert len(pending_rows) == 1
            aid = pending_rows[0]["id"]
            r_ok = cli.post(
                f"/api/approvals/{aid}",
                auth=("admin", "admin-pass-123"),
                headers=_headers(),
                json={"decision": "approve"},
            )
            assert r_ok.status_code == 200
            t.join(timeout=5.0)
            assert executed == ["write_file"]
            joined = "\n".join(stream_chunks)
            assert '"type": "approval_required"' in joined
            assert '"type": "approval_resolved"' in joined
            assert '"type": "done"' in joined
    finally:
        srv.shutdown()
        srv.server_close()


def test_approval_http_endpoints_isolation_csrf_and_conflict(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    agent_store.create_user("alice", "alice-pass", role="member")
    agent_store.create_user("bob", "bob-pass", role="member")

    ev = asyncio.Event()
    agent_core._pending_approvals["apr_alice_01"] = {
        "id": "apr_alice_01",
        "turn_id": "turn_a",
        "session_id": "sess_a",
        "owner": "alice",
        "tool": "shell",
        "risk": "dangerous",
        "args_preview": '{"command":"ls"}',
        "created": time.time(),
        "expires": time.time() + 60.0,
        "decision": None,
        "reason": "",
        "event": ev,
    }

    with TestClient(agent_app.app) as cli:
        assert cli.get("/api/approvals").status_code == 401
        assert cli.post("/api/approvals/apr_alice_01", auth=("alice", "alice-pass"), json={"decision": "approve"}).status_code == 403
        # Mismatched Origin CSRF failure
        assert (
            cli.post(
                "/api/approvals/apr_alice_01",
                auth=("alice", "alice-pass"),
                headers={**_headers(), "Origin": "https://evil.example", "Host": "localhost:9444"},
                json={"decision": "approve"},
            ).status_code
            == 403
        )

        assert cli.get("/api/approvals", auth=("bob", "bob-pass")).json()["approvals"] == []
        assert cli.post(
            "/api/approvals/apr_alice_01",
            auth=("bob", "bob-pass"),
            headers=_headers(),
            json={"decision": "approve"},
        ).status_code == 404

        r_bad = cli.post(
            "/api/approvals/apr_alice_01",
            auth=("alice", "alice-pass"),
            headers=_headers(),
            json={"decision": "maybe"},
        )
        assert r_bad.status_code == 400

        assert cli.get("/api/approvals?session_id=other", auth=("alice", "alice-pass")).json()["approvals"] == []
        rows = cli.get("/api/approvals?session_id=sess_a", auth=("alice", "alice-pass")).json()["approvals"]
        assert len(rows) == 1 and rows[0]["id"] == "apr_alice_01"

        r_ok = cli.post(
            "/api/approvals/apr_alice_01",
            auth=("alice", "alice-pass"),
            headers=_headers(),
            json={"decision": "approve"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["decision"] == "approve"
        assert ev.is_set()

        r_dup = cli.post(
            "/api/approvals/apr_alice_01",
            auth=("alice", "alice-pass"),
            headers=_headers(),
            json={"decision": "deny"},
        )
        assert r_dup.status_code == 409

        # Expired/missing post-timeout approval returns 404
        assert (
            cli.post(
                "/api/approvals/apr_missing_expired",
                auth=("alice", "alice-pass"),
                headers=_headers(),
                json={"decision": "approve"},
            ).status_code
            == 404
        )
