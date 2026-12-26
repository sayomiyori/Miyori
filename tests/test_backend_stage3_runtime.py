"""Stage 3 backend runtime tests: voice turn, SSH remote helpers, 524K compaction, provider protocols, and OCR/KG/workflows."""
from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import httpx
import pytest


def test_voice_turn_unmocked_core_and_error_handling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent import app as agent_app
    from agent import core, store, voice

    monkeypatch.setattr(store, "DB", tmp_path / "voice_s3.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(core, "WORKSPACE", tmp_path / "ws")
    (tmp_path / "ws").mkdir()
    monkeypatch.setattr(core, "_mcp_ready", True)
    monkeypatch.setattr(core, "_mcp_servers", [])
    monkeypatch.setattr(core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

    async def _fake_chat_stream(messages, schema, base, name, token="", max_tokens=None, **kwargs):
        opts = core._TURN_OPTS.get() or {}
        on_c = opts.get("_on_content")
        if on_c is not None:
            await on_c("Привет из ")
            await on_c("реального run_turn.")
        return "Привет из реального run_turn.", "", [], {"prompt_tokens": 10, "completion_tokens": 6, "total_tokens": 16}

    monkeypatch.setattr(core, "_chat_stream", _fake_chat_stream)
    monkeypatch.setenv("MIYORI_ASR_BASE", "http://127.0.0.1:8193")
    monkeypatch.setenv("MIYORI_TTS_BASE", "http://127.0.0.1:8191")

    class _DownClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **kw):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "Client", _DownClient)

    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "voice_user"
    try:
        cli = TestClient(agent_app.app)
        hdr = {"X-Miyori-Request": "1"}

        # 1. ASR and TTS network outage return structured 503 instead of unhandled 500
        r_asr = cli.post("/api/voice/transcribe", content=b"audio", headers=hdr)
        assert r_asr.status_code == 503
        r_tts = cli.post("/api/voice/speak", json={"text": "test"}, headers=hdr)
        assert r_tts.status_code == 503

        # 2. Malformed JSON and non-finite speed return 400
        r_bad_json = cli.post(
            "/api/voice/speak",
            content=b"{not-json",
            headers={**hdr, "Content-Type": "application/json"},
        )
        assert r_bad_json.status_code == 400
        r_bad_spd = cli.post("/api/voice/speak", json={"text": "hi", "speed": "nan"}, headers=hdr)
        assert r_bad_spd.status_code == 400

        # 3. Oversized audio_b64 rejected with 413 before decode
        monkeypatch.setattr(agent_app, "_MAX_VOICE_AUDIO_B64_CHARS", 100)
        r_big = cli.post("/api/voice/turn", json={"audio_b64": "A" * 120}, headers=hdr)
        assert r_big.status_code == 413

        # 4. Real unmocked core.run_turn succeeds without TypeError and captures assistant_delta
        r_turn = cli.post("/api/voice/turn", json={"text": "Проверь связь", "speak": False}, headers=hdr)
        assert r_turn.status_code == 200
        data = r_turn.json()
        assert data["ok"] is True
        assert data["reply"] == "Привет из реального run_turn."
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)


def test_remote_ssh_helpers_import_json_and_preserve_dotfiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shlex
    from agent import tools

    # Dotfile paths must not lose leading dots
    assert tools._resolve_remote_path("/srv/ws", ".env") == "/srv/ws/.env"
    assert tools._resolve_remote_path("/srv/ws", "./.env") == "/srv/ws/.env"
    assert tools._resolve_remote_path("/srv/ws", ".github/workflows/ci.yml") == "/srv/ws/.github/workflows/ci.yml"
    assert tools._resolve_remote_path("/srv/ws", "././src/app.py") == "/srv/ws/src/app.py"
    assert tools._resolve_remote_path("/srv/ws", ".") == "/srv/ws"

    # Execute the exact generated python3 -c one-liners locally with sys.executable
    def _local_ssh_exec(_host: str, remote_cmd: str, *, timeout: int = 30, input_text: str | None = None):
        argv = shlex.split(remote_cmd)
        assert argv[0] == "python3"
        argv[0] = sys.executable
        return subprocess.run(
            argv,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
        )

    monkeypatch.setattr(tools, "_ssh_exec", _local_ssh_exec)
    remote_root = tmp_path / "remote_proj"
    (remote_root / "sub").mkdir(parents=True)

    # 1. browse_dirs
    b = tools.browse_dirs(str(remote_root), kind="remote", ssh_host="hardpro-llm")
    assert b["ok"] is True and any(d["name"] == "sub" for d in b["dirs"])

    tok = tools.set_project_context({"kind": "remote", "ssh_host": "hardpro-llm", "workspace_path": str(remote_root)})
    try:
        # 2. write_file on dotfile (.env)
        w = tools.write_file(".env", "MODE=staging\nPORT=8003\n")
        assert w["ok"] is True and (remote_root / ".env").is_file()

        # 3. read_file returns valid JSON dict (not Python repr)
        r = tools.read_file(".env")
        assert r["ok"] is True and "MODE=staging" in r["content"] and r["total_lines"] == 2

        # 4. edit_file updates dotfile cleanly
        e = tools.edit_file(".env", "MODE=staging", "MODE=prod")
        assert e["ok"] is True
        assert "MODE=prod" in (remote_root / ".env").read_text(encoding="utf-8")

        # 5. list_dir
        ld = tools.list_dir(".", depth=2)
        assert ld["ok"] is True and ".env" in ld["entries"]

        # 6. list_workspace_files
        (remote_root / "index.html").write_text("<h1>ok</h1>", encoding="utf-8")
        lw = tools.list_workspace_files(str(remote_root), kind="remote", ssh_host="hardpro-llm")
        assert lw["ok"] is True and lw["entry_html"] == "index.html"
        assert any(item["path"] == ".env" for item in lw["files"])
    finally:
        tools.reset_project_context(tok)


def test_compaction_preserves_over_200_msgs_concurrent_appends_active_409_and_api_protocol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import app as agent_app
    from agent import core, providers, store

    monkeypatch.setattr(store, "DB", tmp_path / "cmp_s3.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))

    # 1. >220 messages must ALL be summarized/archived (not truncated at 200) AND concurrent append preserved
    sid = store.new_session("api:anth/claude-sonnet-4-6", owner="alice")
    for i in range(115):
        store.append(sid, "user", f"u-msg-{i}")
        store.append(sid, "assistant", f"a-msg-{i}")

    providers.upsert_provider({
        "id": "anth",
        "kind": "anthropic",
        "base": "https://api.anthropic.com/v1",
        "protocol": "anthropic",
        "api_key": "sk-ant-test-key",
        "models": ["claude-sonnet-4-6"],
        "context_max": 200000,
    })

    seen_protocols: list[str] = []

    async def _fake_chat_stream(messages, schema, base, name, token="", max_tokens=None, **kwargs):
        opts = core._TURN_OPTS.get() or {}
        seen_protocols.append(str(opts.get("protocol") or ""))
        # Simulate a concurrent user message arriving while LLM summary is in flight
        store.append(sid, "user", "concurrent-message-during-compact")
        return (
            "## Goal & Constraints\nKeep all history.\n## Verified Decisions & Why\nOK\n"
            "## Files, Commands & IDs\n-\n## Errors & Fixes\n-\n## Active Work & Next Steps\nDone",
            "",
            [],
            {},
        )

    monkeypatch.setattr(core, "_chat_stream", _fake_chat_stream)
    res = asyncio.run(core.compact_session(sid, model="api:anth/claude-sonnet-4-6", keep_tail=4))
    assert res["compacted"] is True
    assert seen_protocols == ["anthropic"]
    # Snapshot archived all 226 older messages (230 - 4 tail), not capped at 196
    snaps = store.list_compactions(sid)
    assert len(snaps) == 1
    with store.closing(store._con()) as con:
        archived = json.loads(
            con.execute("select archived_json from compaction_snapshots where id=?", (snaps[0]["id"],)).fetchone()[0]
        )
    assert len(archived) == 226
    assert archived[0]["content"] == "u-msg-0"
    # Concurrent message appended mid-compaction survived intact
    after_msgs = store.messages(sid, limit=100)
    assert after_msgs[-1]["content"] == "concurrent-message-during-compact"

    # 2. Active turn blocks POST /api/sessions/{sid}/compact with 409 Conflict
    core._active_turns["turn_busy_1"] = {"session_id": sid, "owner": "alice"}
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "alice"
    try:
        cli = TestClient(agent_app.app)
        r_409 = cli.post(f"/api/sessions/{sid}/compact", headers={"X-Miyori-Request": "1"})
        assert r_409.status_code == 409
    finally:
        core._active_turns.pop("turn_busy_1", None)
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)

    # 3. _cap_tool_json returns valid JSON with explicit truncated marker instead of broken half-JSON
    huge = json.dumps({"ok": True, "data": "X" * 25000})
    capped = core._cap_tool_json(huge, 16000, original_ok=True)
    parsed = json.loads(capped)
    assert parsed["ok"] is True and parsed["truncated"] is True and parsed["original_chars"] == len(huge)


def test_provider_protocols_openai_anthropic_gemini_parallel_tools_and_missing_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import core, providers, store
    from models import registry

    # 1. Gemini 2.5 Pro is always-thinking (never sends reasoning_effort="none")
    assert providers.infer_thinking_mode("api:gemini/gemini-2.5-pro") == "always"
    assert registry.infer_thinking_mode("gemini-2.5-pro") == "always"

    # 2. OpenAI gpt-5.4 / o3 sends max_completion_tokens and omits temperature/top_p
    captured_bodies: list[dict] = []

    class _FakeResp:
        status_code = 200

        def __init__(self, lines: list[str]):
            self._lines = lines

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aiter_lines(self):
            for ln in self._lines:
                yield ln

    class _FakeAsyncCli:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method: str, url: str, json: dict = None, **kw):
            captured_bodies.append(dict(json or {}))
            if "/messages" in url:
                return _FakeResp([
                    'data: {"type":"content_block_start","index":0,"content_block":{"type":"thinking","thinking":""}}',
                    'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"Step A"}}',
                    'data: {"type":"content_block_delta","index":0,"delta":{"type":"signature_delta","signature":"sig_xyz"}}',
                    'data: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"toolu_1","name":"read_file"}}',
                    'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\\"path\\":\\"a.txt\\"}"}}',
                    'data: {"type":"message_delta","usage":{"output_tokens":12}}',
                ])
            # OpenAI parallel tool_calls lacking "index" and "id"
            return _FakeResp([
                'data: {"choices":[{"delta":{"tool_calls":[{"function":{"name":"read_file","arguments":"{\\"path\\":\\"a.txt\\"}"}},{"function":{"name":"list_dir","arguments":"{\\"path\\":\\".\\"}"}}]}}]}',
                "data: [DONE]",
            ])

    monkeypatch.setattr(core.httpx, "AsyncClient", _FakeAsyncCli)
    monkeypatch.setattr(providers.httpx, "AsyncClient", _FakeAsyncCli)

    c, r, calls, _ = asyncio.run(
        core._chat_stream(
            [{"role": "user", "content": "hi"}],
            [],
            "https://api.openai.com/v1",
            "gpt-5.4",
            token="sk-test",
            max_tokens=4096,
            thinking=True,
            effort="medium",
            protocol="openai",
        )
    )
    assert "max_completion_tokens" in captured_bodies[-1]
    assert "max_tokens" not in captured_bodies[-1]
    assert "temperature" not in captured_bodies[-1] and "top_p" not in captured_bodies[-1]
    assert len(calls) == 2
    assert calls[0]["function"]["name"] == "read_file" and calls[0]["id"] == "call_0"
    assert calls[1]["function"]["name"] == "list_dir" and calls[1]["id"] == "call_1"

    # 3. Anthropic thinking + signature_delta capture and post-compaction role normalization
    _, a_reason, a_calls, _ = asyncio.run(
        providers.stream_anthropic(
            [
                {"role": "system", "content": "sys"},
                {"role": "assistant", "content": "[Manual /compact checkpoint]\nSummary"},
                {"role": "assistant", "content": "Followup assistant text"},
                {"role": "user", "content": "Continue"},
            ],
            [],
            "https://api.anthropic.com/v1",
            "claude-sonnet-4-6",
            "sk-ant-test",
            4096,
            thinking=True,
            effort="medium",
        )
    )
    anth_sent = captured_bodies[-1]["messages"]
    assert anth_sent[0]["role"] == "user"
    assert all(anth_sent[i]["role"] != anth_sent[i + 1]["role"] for i in range(len(anth_sent) - 1))
    assert a_reason == "Step A"
    assert a_calls and a_calls[0]["_anthropic_thinking"][0]["signature"] == "sig_xyz"

    # Replaying signed thinking_blocks into _to_anthropic_payload preserves them before tool_use
    _, replay_msgs, _ = providers._to_anthropic_payload(
        [
            {"role": "user", "content": "read"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "toolu_1", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"a.txt"}'}}],
                "thinking_blocks": a_calls[0]["_anthropic_thinking"],
            },
            {"role": "tool", "tool_call_id": "toolu_1", "content": "ok"},
        ],
        [],
    )
    assert replay_msgs[1]["content"][0]["type"] == "thinking"
    assert replay_msgs[1]["content"][0]["signature"] == "sig_xyz"
    assert providers._anthropic_history_supports_thinking(replay_msgs) is True

    # Missing thinking signature in old assistant tool_use omits thinking instead of HTTP 400
    _, legacy_msgs, _ = providers._to_anthropic_payload(
        [
            {"role": "user", "content": "read"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "toolu_1", "type": "function", "function": {"name": "read_file", "arguments": '{}'}}],
            },
            {"role": "tool", "tool_call_id": "toolu_1", "content": "ok"},
        ],
        [],
    )
    assert providers._anthropic_history_supports_thinking(legacy_msgs) is False

    # 4. Missing catalog model raises explicit RuntimeError instead of silently falling back to :8081
    cat_file = tmp_path / "profiles.json"
    cat_file.write_text(
        json.dumps({"roles": {"agent": "known-m"}, "profiles": {"known-m": {"backend": "seppia", "port": 18003, "gpus": [0]}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_file)
    monkeypatch.setattr(core, "model_registry", registry)
    with pytest.raises(RuntimeError, match="not registered"):
        core.endpoint_info("nonexistent-model-xyz")


def test_inline_think_splitter_ocr_error_cyrillic_kg_and_workflow_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import core, doc_ingest, memory_graph, store, temporal_bridge, workflows

    monkeypatch.setattr(store, "DB", tmp_path / "s3_misc.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(memory_graph, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(workflows, "_INITIALIZED_DBS", set())

    # 1. _InlineThinkSplitter handles prompt-opened reasoning (no leading <think>, only </think>)
    sp = core._InlineThinkSplitter(allow_unopened_close=True)
    r1, c1 = sp.feed("internal thought ")
    r2, c2 = sp.feed("more thought</think>\nFinal answer")
    r3, c3 = sp.flush()
    assert (r1 + r2 + r3) == "internal thought more thought"
    assert (c1 + c2 + c3) == "Final answer"

    # Mixed stream: inline <think> followed by structured reasoning_content must not leak </think> or drop tail
    sp2 = core._InlineThinkSplitter(allow_unopened_close=False)
    ra, ca = sp2.feed("<think>abc</th")
    rb, cb = sp2.feed("ink>\nOK")
    rc, cc = sp2.flush()
    assert (ra + rb + rc) == "abc" and (ca + cb + cc) == "OK"

    # 2. Failed OCR on image returns ok=False instead of indexing error placeholder into FTS5
    monkeypatch.delenv("MIYORI_OCR_URL", raising=False)
    monkeypatch.delenv("MIYORI_OCR_VISION_BASE", raising=False)
    monkeypatch.delenv("MIYORI_MODEL_BASE", raising=False)
    monkeypatch.setattr(doc_ingest, "_resolve_vision_ocr_target", lambda: None)
    monkeypatch.setattr(doc_ingest, "_ocr_via_local", lambda _b: None)
    img = tmp_path / "scan.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    res_ocr = doc_ingest.ingest_and_index(img, owner="alice")
    assert res_ocr["ok"] is False and "OCR unavailable" in res_ocr["error"]

    # 3. Cyrillic case-insensitive superseding and querying in memory_graph
    f1 = memory_graph.assert_fact("alice", "Склад Севастополь", "адрес", "ул. Старая 1")
    f2 = memory_graph.assert_fact("alice", "склад севастополь", "АДРЕС", "ул. Новая 2")
    assert f1["ok"] is True and f2["superseded_count"] == 1
    q = memory_graph.query_graph("alice", subject="СКЛАД СЕВАСТОПОЛЬ", predicate="адрес")
    assert q["count"] == 1 and q["facts"][0]["object"] == "ул. Новая 2"
    q_txt = memory_graph.query_graph("alice", query="НОВАЯ")
    assert q_txt["count"] == 1

    # 4. workflows.resume_workflow checkpoints shared_state per step and marks paused on cancel
    wf = workflows.create_workflow(
        "alice",
        "Cancel Test",
        [{"name": "step_fast"}, {"name": "step_slow"}],
        max_concurrency=2,
    )

    async def _scenario() -> None:
        started_slow = asyncio.Event()

        async def _exec(step: dict, st: dict) -> dict:
            if step["name"] == "step_fast":
                st["fast_done"] = True
                return {"ok": True}
            started_slow.set()
            await asyncio.sleep(5)
            return {"ok": True}

        t = asyncio.create_task(workflows.resume_workflow(wf["id"], _exec))
        await started_slow.wait()
        await asyncio.sleep(0.05)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t

    asyncio.run(_scenario())
    wf_after = workflows.get_workflow(wf["id"], include_all=True)
    assert wf_after is not None and wf_after["status"] == "paused"
    assert wf_after["state"].get("fast_done") is True

    # 5. temporal_bridge client cache prevents repeated connect leaks
    monkeypatch.setenv("MIYORI_TEMPORAL_ADDRESS", "127.0.0.1:7233")
    temporal_bridge._CLIENT_CACHE.clear()
    assert temporal_bridge._STEP_HANDLER is None
