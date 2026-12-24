"""Durable turn tracking (T-2.1) and cooperative cancellation across reconnects (T-2.2)."""
from __future__ import annotations

import asyncio
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import core as agent_core
from agent import providers as agent_providers
from agent import store as agent_store


def _setup_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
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


def _headers():
    return {"X-Miyori-Request": "1"}


def _start_sse_llm(delay_s: float = 0.0, text: str = "done-answer", chunk_count: int = 1, chunk_delay: float = 0.05):
    state = {"aborted": False, "calls": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            _ = self.rfile.read(length)
            state["calls"] += 1
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for i in range(max(1, chunk_count)):
                    piece = text if i == 0 else f" part{i}"
                    chunk = json.dumps(
                        {"choices": [{"delta": {"content": piece}}], "usage": {"prompt_tokens": 10, "completion_tokens": 3}}
                    )
                    self.wfile.write(f"data: {chunk}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    if chunk_count > 1:
                        time.sleep(chunk_delay)
                if delay_s > 0:
                    steps = max(1, int(delay_s / 0.05))
                    for _ in range(steps):
                        time.sleep(0.05)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except OSError:
                state["aborted"] = True

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1], state


def test_startup_recovery_and_terminal_immutability(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    agent_store.create_turn("t_work", "s1", owner="admin", model="m1")
    for idx, term in enumerate(("completed", "failed", "cancelled")):
        tid = f"t_{term}"
        agent_store.create_turn(tid, "s1", owner="admin", model="m1")
        agent_store.update_turn(tid, status=term, steps=idx + 1, error=f"err_{term}", finished=100.0 + idx)

    with TestClient(agent_app.app):
        pass

    assert agent_store.get_turn("t_work")["status"] == "interrupted"
    # Interrupted is also terminal and cannot be overwritten back to completed/working.
    for term in ("completed", "failed", "cancelled", "interrupted"):
        tid = "t_work" if term == "interrupted" else f"t_{term}"
        res = agent_store.update_turn(tid, status="completed" if term != "completed" else "failed", finished=999.0)
        assert res is not None and res["status"] == term


def test_turn_lifecycle_completed_and_failed(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    srv, port, _ = _start_sse_llm(delay_s=0.0, text="hello durable")
    monkeypatch.setattr(agent_core, "model_registry", None)
    monkeypatch.setattr(agent_core, "MODEL_BASE", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(agent_core, "MODEL_NAME", "mock-llm")

    try:
        with TestClient(agent_app.app) as cli:
            with cli.stream(
                "POST",
                "/api/chat",
                auth=("admin", "admin-pass-123"),
                headers=_headers(),
                json={"text": "hi"},
            ) as r:
                assert r.status_code == 200
                body = r.read().decode("utf-8")
            assert '"type": "turn"' in body
            assert '"type": "done"' in body

            turns = cli.get("/api/turns", auth=("admin", "admin-pass-123")).json()["turns"]
            assert len(turns) == 1
            assert turns[0]["status"] == "completed"
            assert turns[0]["steps"] == 1
            assert turns[0]["finished"] is not None

            # Failure transition when upstream port rejects connection
            monkeypatch.setattr(agent_core, "MODEL_BASE", "http://127.0.0.1:1")
            with cli.stream(
                "POST",
                "/api/chat",
                auth=("admin", "admin-pass-123"),
                headers=_headers(),
                json={"text": "fail now"},
            ) as r2:
                assert r2.status_code == 200
                _ = r2.read()

            turns2 = cli.get("/api/turns", auth=("admin", "admin-pass-123")).json()["turns"]
            assert turns2[0]["status"] == "failed"
            assert turns2[0]["error"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_auth_csrf_tenant_isolation_and_real_run_turn_cancel(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    agent_store.create_user("alice", "alice-pass", role="member")
    agent_store.create_user("bob", "bob-pass", role="member")
    srv, port, _ = _start_sse_llm(text="chunk", chunk_count=40, chunk_delay=0.05)
    monkeypatch.setattr(agent_core, "model_registry", None)
    monkeypatch.setattr(agent_core, "MODEL_BASE", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(agent_core, "MODEL_NAME", "mock-llm")

    async def scenario() -> str:
        sid = agent_store.new_session("mock-llm", owner="alice")
        tid = "turn_real_alice_01"
        events: list[dict] = []
        turn_emitted = asyncio.Event()

        async def emit(ev: dict) -> None:
            events.append(ev)
            if ev.get("type") == "turn":
                turn_emitted.set()

        # Direct call to core.run_turn tests self-registration & cancellation without app.py wrapper.
        task = asyncio.create_task(
            agent_core.run_turn(sid, "stream slowly", emit, "mock-llm", owner="alice", turn_id=tid)
        )
        await turn_emitted.wait()

        assert agent_store.get_turn(tid, owner="bob", allow_legacy=False) is None
        assert agent_core.cancel_turn(tid, owner="bob", allow_legacy=False) is None

        res = agent_core.cancel_turn(tid, owner="alice", allow_legacy=False)
        assert res is not None and res["ok"] is True and res["was_active"] is True

        with pytest.raises(asyncio.CancelledError):
            await task

        assert tid not in agent_core._active_turns
        assert any(e.get("type") == "cancelled" for e in events)
        row = agent_store.get_turn(tid, owner="alice", allow_legacy=False)
        assert row is not None and row["status"] == "cancelled"
        return tid

    try:
        tid = asyncio.run(scenario())
        with TestClient(agent_app.app) as cli:
            assert cli.get("/api/turns").status_code == 401
            assert cli.get(f"/api/turns/{tid}").status_code == 401
            assert cli.post(f"/api/turns/{tid}/cancel", auth=("alice", "alice-pass")).status_code == 403

            assert cli.get("/api/turns", auth=("bob", "bob-pass")).json()["turns"] == []
            assert cli.get(f"/api/turns/{tid}", auth=("bob", "bob-pass")).status_code == 404
            assert cli.post(f"/api/turns/{tid}/cancel", auth=("bob", "bob-pass"), headers=_headers()).status_code == 404

            r_alice = cli.get(f"/api/turns/{tid}", auth=("alice", "alice-pass"))
            assert r_alice.status_code == 200
            assert r_alice.json()["turn"]["status"] == "cancelled"
    finally:
        srv.shutdown()
        srv.server_close()


def test_mid_tool_batch_cancel_writes_synthetic_tool_results(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    tid = "turn_tool_cancel_01"

    async def fake_chat_stream(messages, schema, base, name, token="", **kwargs):
        return (
            "",
            "",
            [
                {"id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a.txt"}'}},
                {"id": "call_2", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "b.txt"}'}},
            ],
            {"prompt_tokens": 5, "completion_tokens": 5},
        )

    def fake_tool_call(name: str, args: dict):
        if args.get("path") == "a.txt":
            return {"ok": True, "content": "alpha"}
        return {"ok": True, "content": "beta"}

    monkeypatch.setattr(agent_core, "_chat_stream", fake_chat_stream)
    monkeypatch.setattr(agent_core.tools, "call", fake_tool_call)
    monkeypatch.setattr(agent_core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

    async def run() -> str:
        sid = agent_store.new_session("mock-llm", owner="admin")
        events: list[dict] = []

        async def emit(ev: dict) -> None:
            events.append(ev)
            if ev.get("type") == "tool_result" and ev.get("name") == "read_file":
                # Cancel after first tool call completes, before second tool call begins.
                agent_core.cancel_turn(tid, owner="admin", allow_legacy=True)

        with pytest.raises(asyncio.CancelledError):
            await agent_core.run_turn(sid, "read two files", emit, "mock-llm", owner="admin", turn_id=tid)
        return sid

    sid = asyncio.run(run())
    msgs = agent_store.messages(sid)
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert len(tool_msgs) == 2
    ids = {m["extra"]["tool_call_id"]: json.loads(m["content"]) for m in tool_msgs}
    assert ids["call_1"] == {"ok": True, "content": "alpha"}
    assert ids["call_2"]["ok"] is False
    assert "cancelled" in ids["call_2"]["error"]
    assert agent_store.get_turn(tid)["status"] == "cancelled"


def test_v1_chat_cross_owner_session_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    agent_store.create_user("alice", "alice-pass", role="member")
    agent_store.create_user("bob", "bob-pass", role="member")
    alice_sid = agent_store.new_session("mock-llm", owner="alice")

    with TestClient(agent_app.app) as cli:
        r = cli.post(
            "/v1/chat/completions",
            auth=("bob", "bob-pass"),
            headers={"X-Miyori-Session-Id": alice_sid, **_headers()},
            json={"model": "miyori-agent", "messages": [{"role": "user", "content": "hijack"}], "stream": False},
        )
        assert r.status_code == 404


async def _run_asgi_disconnect(body: dict[str, object]) -> tuple[list[dict], str, str]:
    in_q: asyncio.Queue[dict] = asyncio.Queue()
    out_q: asyncio.Queue[dict] = asyncio.Queue()
    await in_q.put(
        {
            "type": "http.request",
            "body": json.dumps(body).encode("utf-8"),
            "more_body": False,
        }
    )
    auth_b64 = base64.b64encode(b"admin:admin-pass-123").decode("ascii")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/chat",
        "raw_path": b"/api/chat",
        "query_string": b"",
        "headers": [
            (b"authorization", f"Basic {auth_b64}".encode("ascii")),
            (b"x-miyori-request", b"1"),
            (b"content-type", b"application/json"),
        ],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 9444),
    }

    async def receive() -> dict:
        return await in_q.get()

    async def send(msg: dict) -> None:
        await out_q.put(msg)

    app_task = asyncio.create_task(agent_app.app(scope, receive, send))
    sent: list[dict] = []
    sid = ""
    tid = ""
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            msg = await asyncio.wait_for(out_q.get(), timeout=2.0)
            sent.append(msg)
            raw = (msg.get("body") or b"").decode("utf-8", errors="ignore")
            if '"type": "session"' in raw:
                for line in raw.splitlines():
                    if line.startswith("data:") and '"session"' in line:
                        sid = json.loads(line[5:].strip()).get("id", "")
            if msg.get("type") == "http.response.body" and '"type": "turn"' in raw:
                for line in raw.splitlines():
                    if line.startswith("data:") and '"turn"' in line:
                        tid = json.loads(line[5:].strip()).get("id", "")
                break
        assert tid
        await in_q.put({"type": "http.disconnect"})
        await asyncio.wait_for(app_task, timeout=5.0)
    finally:
        if not app_task.done():
            app_task.cancel()
            try:
                await app_task
            except BaseException:
                pass
    while not out_q.empty():
        sent.append(out_q.get_nowait())
    return sent, sid, tid


def test_asgi_http_disconnect_keeps_persistent_turn_running(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    srv, port, _ = _start_sse_llm(text="chunk", chunk_count=16, chunk_delay=0.05)
    monkeypatch.setattr(agent_core, "model_registry", None)
    monkeypatch.setattr(agent_core, "MODEL_BASE", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(agent_core, "MODEL_NAME", "mock-llm")

    async def scenario() -> None:
        sent, sid, tid = await _run_asgi_disconnect({"text": "long streaming request"})
        assert not any(
            m.get("type") == "http.response.body" and b'"type": "eof"' in (m.get("body") or b"")
            for m in sent
        )
        # Immediately after disconnect, the turn is still running in the background.
        assert tid in agent_core._active_turns
        turns = agent_store.list_turns(owner="admin", allow_legacy=True, limit=10)
        assert len(turns) == 1
        assert turns[0]["status"] == "working"

        # Wait for background completion and verify persisted message.
        deadline = time.monotonic() + 5.0
        while tid in agent_core._active_turns and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert agent_core._active_turns == {}
        row = agent_store.get_turn(tid, owner="admin", allow_legacy=True)
        assert row is not None and row["status"] == "completed"
        msgs = agent_store.messages(sid)
        assert any(m["role"] == "assistant" and "chunk" in m["content"] for m in msgs)

    try:
        asyncio.run(scenario())
    finally:
        srv.shutdown()
        srv.server_close()

    # /api/sessions/{sid}/messages returns active_turn=None once completed.
    sessions = agent_store.sessions(owner="admin", allow_legacy=True)
    with TestClient(agent_app.app) as cli:
        r = cli.get(f"/api/sessions/{sessions[0]['id']}/messages", auth=("admin", "admin-pass-123"), headers=_headers())
        assert r.status_code == 200
        assert r.json()["active_turn"] is None


def test_detached_turn_can_be_cancelled_explicitly(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    srv, port, _ = _start_sse_llm(text="chunk", chunk_count=60, chunk_delay=0.05)
    monkeypatch.setattr(agent_core, "model_registry", None)
    monkeypatch.setattr(agent_core, "MODEL_BASE", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(agent_core, "MODEL_NAME", "mock-llm")

    async def scenario() -> None:
        _, _sid, tid = await _run_asgi_disconnect({"text": "long streaming request"})
        assert tid in agent_core._active_turns
        res = agent_core.cancel_turn(tid, owner="admin", allow_legacy=True)
        assert res is not None and res["ok"] is True
        deadline = time.monotonic() + 5.0
        while tid in agent_core._active_turns and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert agent_core._active_turns == {}
        row = agent_store.get_turn(tid, owner="admin", allow_legacy=True)
        assert row is not None and row["status"] == "cancelled"

    try:
        asyncio.run(scenario())
    finally:
        srv.shutdown()
        srv.server_close()


def test_ephemeral_disconnect_cancels_turn(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    srv, port, _ = _start_sse_llm(text="chunk", chunk_count=60, chunk_delay=0.05)
    monkeypatch.setattr(agent_core, "model_registry", None)
    monkeypatch.setattr(agent_core, "MODEL_BASE", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(agent_core, "MODEL_NAME", "mock-llm")

    async def scenario() -> None:
        _, _sid, tid = await _run_asgi_disconnect({"text": "ephemeral request", "ephemeral": True})
        assert tid not in agent_core._active_turns
        assert agent_core._active_turns == {}
        assert agent_store.get_turn(tid, owner="admin", allow_legacy=True) is None

    try:
        asyncio.run(scenario())
    finally:
        srv.shutdown()
        srv.server_close()


def test_lifespan_shutdown_interrupts_turns_and_session_drop_cancels(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)

    async def shutdown_scenario() -> None:
        sid = agent_store.new_session("mock-llm", owner="admin")
        tid = "turn_shutdown_01"
        ev = agent_core.register_turn(tid, sid, owner="admin", allow_legacy=True)
        agent_store.create_turn(tid, sid, owner="admin", model="mock-llm")

        async def sleeper() -> None:
            await asyncio.sleep(10.0)

        t = asyncio.create_task(sleeper())
        agent_core.bind_turn_task(tid, t)
        count = await agent_core.cancel_all_active_turns(timeout=1.0)
        assert count == 1
        assert ev.is_set()
        assert agent_store.get_turn(tid)["status"] == "interrupted"
        agent_core.unregister_turn(tid)

    asyncio.run(shutdown_scenario())

    # Dropping a session deletes its turns rows cleanly and leaves other sessions intact.
    s_keep = agent_store.new_session("mock-llm", owner="admin")
    s_drop = agent_store.new_session("mock-llm", owner="admin")
    agent_store.create_turn("t_keep", s_keep, owner="admin", model="mock-llm")
    agent_store.create_turn("t_drop", s_drop, owner="admin", model="mock-llm")

    with TestClient(agent_app.app) as cli:
        r = cli.delete(f"/api/sessions/{s_drop}", auth=("admin", "admin-pass-123"), headers=_headers())
        assert r.status_code == 200
    assert agent_store.get_turn("t_drop") is None
    assert agent_store.get_turn("t_keep") is not None


def test_anthropic_cancel_event_stops_before_request(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    ev = asyncio.Event()
    ev.set()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            agent_providers.stream_anthropic(
                [{"role": "user", "content": "hi"}],
                [],
                "https://api.anthropic.com/v1",
                "claude-test",
                "sk-test",
                512,
                cancel_event=ev,
            )
        )


def test_api_chat_emits_sse_keepalive_during_silent_tool(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(agent_app, "SSE_KEEPALIVE_S", 0.05)

    async def fake_run_turn(*args, **kwargs):
        emit = kwargs.get("emit") or args[2]
        await asyncio.sleep(0.18)
        await emit({"type": "assistant", "text": "done"})
        await emit({"type": "done", "text": "done", "usage": {}})

    monkeypatch.setattr(agent_core, "run_turn", fake_run_turn)

    with TestClient(agent_app.app) as cli:
        r = cli.post(
            "/api/chat",
            auth=("admin", "admin-pass-123"),
            headers=_headers(),
            json={"text": "generate video"},
        )
        assert r.status_code == 200
        assert ": keepalive\n\n" in r.text
        events = [
            json.loads(line[5:].strip())
            for line in r.text.splitlines()
            if line.startswith("data:") and line[5:].strip().startswith("{")
        ]
        kinds = [ev.get("type") for ev in events]
        assert "assistant" in kinds
        assert "eof" in kinds


def test_v1_chat_stream_emits_sse_keepalive_during_silent_tool(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(agent_app, "SSE_KEEPALIVE_S", 0.05)

    async def fake_run_turn(*args, **kwargs):
        emit = kwargs.get("emit") or args[2]
        await asyncio.sleep(0.18)
        await emit({"type": "assistant", "text": "done"})
        await emit({"type": "done", "text": "done", "usage": {}})

    monkeypatch.setattr(agent_core, "run_turn", fake_run_turn)

    with TestClient(agent_app.app) as cli:
        r = cli.post(
            "/v1/chat/completions",
            auth=("admin", "admin-pass-123"),
            headers=_headers(),
            json={"model": "miyori-agent", "messages": [{"role": "user", "content": "generate video"}], "stream": True},
        )
        assert r.status_code == 200
        assert ": keepalive\n\n" in r.text
        assert "done" in r.text
        assert "data: [DONE]" in r.text
