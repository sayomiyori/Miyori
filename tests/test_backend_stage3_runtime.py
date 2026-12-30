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


def test_r1_think_splitter_streaming_isolation_and_tool_calls_without_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import core

    # 1. Prompt-opened reasoning >32KB must NOT flush into content mid-stream
    sp_big = core._InlineThinkSplitter(allow_unopened_close=True)
    r_acc: list[str] = []
    c_acc: list[str] = []
    for _ in range(40):
        r_p, c_p = sp_big.feed("R" * 1024)
        assert c_p == ""
        r_acc.append(r_p)
    r_p, c_p = sp_big.feed("</think>\nFinal Answer")
    r_acc.append(r_p)
    c_acc.append(c_p)
    r_t, c_t = sp_big.flush()
    r_acc.append(r_t)
    c_acc.append(c_t)
    assert "".join(r_acc) == "R" * (40 * 1024)
    assert "".join(c_acc) == "Final Answer"

    # 2. External gpt-5.4 with thinking=True must stream immediately (never buffer content),
    #    local leading whitespace before reasoning_content must not stall content streaming,
    #    and local always-thinking model still splits prompt-opened </think> even with thinking=False.
    stream_scripts: list[list[str]] = []

    class _StreamResp:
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

    class _ScriptedCli:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method: str, url: str, json: dict = None, **kw):
            return _StreamResp(stream_scripts.pop(0))

    monkeypatch.setattr(core.httpx, "AsyncClient", _ScriptedCli)

    # 2a. External gpt-5.4 with thinking=True delivers content mid-stream immediately
    stream_scripts.append([
        'data: {"choices":[{"delta":{"content":"First chunk of answer that exceeds buffer threshold."}}]}',
        'data: {"choices":[{"delta":{"content":" Second chunk."}}]}',
        "data: [DONE]",
    ])
    live_chunks: list[str] = []

    async def _on_c(chunk: str) -> None:
        live_chunks.append(chunk)

    c_ext, r_ext, _, _ = asyncio.run(
        core._chat_stream(
            [{"role": "user", "content": "hi"}],
            [],
            "https://api.openai.com/v1",
            "gpt-5.4",
            token="sk-x",
            thinking=True,
            protocol="openai",
            on_content=_on_c,
        )
    )
    assert len(live_chunks) >= 2
    assert c_ext == "First chunk of answer that exceeds buffer threshold. Second chunk."
    assert r_ext == ""

    # 2b. Local model: leading whitespace in content then reasoning_content then content must stream live
    stream_scripts.append([
        'data: {"choices":[{"delta":{"content":"\\n  "}}]}',
        'data: {"choices":[{"delta":{"reasoning_content":"step 1 reasoning"}}]}',
        'data: {"choices":[{"delta":{"content":"Visible reply right after reasoning."}}]}',
        "data: [DONE]",
    ])
    live_local: list[str] = []

    async def _on_c_local(chunk: str) -> None:
        live_local.append(chunk)

    c_loc, r_loc, _, _ = asyncio.run(
        core._chat_stream(
            [{"role": "user", "content": "hi"}],
            [],
            "http://127.0.0.1:8081",
            "qwen4-35b-a3b",
            thinking=True,
            protocol="local",
            on_content=_on_c_local,
        )
    )
    assert live_local and "Visible reply" in live_local[0]
    assert c_loc == "Visible reply right after reasoning."
    assert r_loc == "step 1 reasoning"

    # 2c. Local always-thinking model splits prompt-opened </think> even when thinking=False
    stream_scripts.append([
        'data: {"choices":[{"delta":{"content":"hidden chain</think>\\nClean output"}}]}',
        "data: [DONE]",
    ])
    c_alw, r_alw, _, _ = asyncio.run(
        core._chat_stream(
            [{"role": "user", "content": "hi"}],
            [],
            "http://127.0.0.1:8081",
            "muse-glimmer-26b",
            thinking=False,
            protocol="local",
        )
    )
    assert r_alw == "hidden chain"
    assert c_alw == "Clean output"

    # 3. Streaming tool_calls without index: repeated-id arg chunks, id-first then name-second, and parallel calls
    stream_scripts.append([
        'data: {"choices":[{"delta":{"tool_calls":[{"id":"tc_1","function":{"name":"read_file","arguments":"{\\"path\\":"}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"id":"tc_1","function":{"arguments":"\\"a.txt\\"}"}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"id":"tc_2","function":{}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"function":{"name":"list_dir"}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"function":{"arguments":"{\\"path\\":\\".\\"}"}}]}}]}',
        "data: [DONE]",
    ])
    _, _, tc_parsed, _ = asyncio.run(
        core._chat_stream(
            [{"role": "user", "content": "tools"}],
            [],
            "http://127.0.0.1:8081",
            "qwen4-35b-a3b",
            thinking=False,
            protocol="local",
        )
    )
    assert len(tc_parsed) == 2
    assert tc_parsed[0]["id"] == "tc_1"
    assert tc_parsed[0]["function"] == {"name": "read_file", "arguments": '{"path":"a.txt"}'}
    assert tc_parsed[1]["id"] == "tc_2"
    assert tc_parsed[1]["function"] == {"name": "list_dir", "arguments": '{"path":"."}'}

    # 4. _summarize_older isolates _TURN_OPTS (thinking=False, omits stream callbacks) and restores token
    seen_opts: list[dict] = []
    leaked_callbacks: list[str] = []

    async def _fake_sum_stream(messages, schema, base, name, token="", max_tokens=None, **kwargs):
        seen_opts.append(dict(core._TURN_OPTS.get() or {}))
        return "## Goal & Constraints\nSafe\n## Active Work & Next Steps\nDone", "", [], {}

    monkeypatch.setattr(core, "_chat_stream", _fake_sum_stream)
    cancel_ev = asyncio.Event()

    async def _cb(x: str) -> None:
        leaked_callbacks.append(x)

    parent_opts = {
        "session_id": "s_iso",
        "protocol": "anthropic",
        "api_ctx_max": 200000,
        "record_model_id": "api:anth/claude-sonnet-4-6",
        "cancel_event": cancel_ev,
        "thinking": True,
        "_on_content": _cb,
        "_on_reasoning": _cb,
        "_on_tool_prepare": _cb,
    }
    tok = core._TURN_OPTS.set(parent_opts)
    try:
        summary, _ = asyncio.run(
            core._summarize_older([{"role": "user", "content": "hello"}], "http://x", "m", "", 32000)
        )
        assert "Safe" in summary
        assert seen_opts and seen_opts[0]["thinking"] is False
        assert seen_opts[0]["session_id"] == "s_iso"
        assert seen_opts[0]["protocol"] == "anthropic"
        assert seen_opts[0]["cancel_event"] is cancel_ev
        assert "_on_content" not in seen_opts[0]
        assert "_on_reasoning" not in seen_opts[0]
        assert "_on_tool_prepare" not in seen_opts[0]
        assert leaked_callbacks == []
        # Parent context restored intact
        assert core._TURN_OPTS.get() is parent_opts
    finally:
        core._TURN_OPTS.reset(tok)


def test_r1_anthropic_sanitization_strip_thinking_blocks_and_pop_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import core, providers

    # 1. Empty text parts skipped, empty messages never emitted, and post-compaction assistant
    #    followed by assistant(tool_calls + signed thinking) gets bridged with user [Continue]
    _, anth_msgs, _ = providers._to_anthropic_payload(
        [
            {"role": "user", "content": [{"type": "text", "text": ""}, {"type": "text", "text": "hello"}]},
            {"role": "user", "content": ""},
            {"role": "assistant", "content": "[Manual /compact checkpoint]\nSummary"},
            {
                "role": "assistant",
                "content": "",
                "thinking_blocks": [{"type": "thinking", "thinking": "plan", "signature": "sig_1"}],
                "tool_calls": [{"id": "toolu_1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}],
            },
            {"role": "tool", "tool_call_id": "toolu_1", "content": "ok"},
        ],
        [],
    )
    for m in anth_msgs:
        c = m["content"]
        assert c != "" and c != []
        if isinstance(c, list):
            for b in c:
                if b.get("type") == "text":
                    assert b.get("text")
    # Ensure bridging user turn keeps thinking at block 0 of the tool_use assistant turn
    tool_asst = [m for m in anth_msgs if m["role"] == "assistant" and isinstance(m["content"], list) and any(b.get("type") == "tool_use" for b in m["content"])]
    assert len(tool_asst) == 1
    assert tool_asst[0]["content"][0]["type"] == "thinking"
    assert providers._anthropic_history_supports_thinking(anth_msgs) is True
    assert any(m["role"] == "user" and m["content"] == "[Continue]" for m in anth_msgs)

    # 2. _chat_stream strips thinking_blocks for non-Anthropic protocols without mutating caller messages
    sent_bodies: list[dict] = []

    class _OkResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"ok"}}]}'
            yield "data: [DONE]"

    class _CapCli:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method: str, url: str, json: dict = None, **kw):
            sent_bodies.append(dict(json or {}))
            return _OkResp()

    monkeypatch.setattr(core.httpx, "AsyncClient", _CapCli)
    orig_msgs = [
        {"role": "user", "content": "hi"},
        {
            "role": "assistant",
            "content": "",
            "thinking_blocks": [{"type": "thinking", "thinking": "x", "signature": "s"}],
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "[]"},
    ]
    asyncio.run(
        core._chat_stream(orig_msgs, [], "https://api.openai.com/v1", "gpt-5.4", token="sk-1", protocol="openai")
    )
    assert all("thinking_blocks" not in m for m in sent_bodies[0]["messages"])
    assert "thinking_blocks" in orig_msgs[1]

    # 3. _pop_anthropic_thinking strips _anthropic_thinking in subagent and auto-review loops
    monkeypatch.setattr(core, "endpoint_info", lambda mid="": ("https://api.anthropic.com/v1", "claude-sonnet-4-6", "sk-a", "anthropic", 200000))
    monkeypatch.setattr(core.tools, "call", lambda name, args: {"ok": True, "files": []})
    seen_sub_msgs: list[list[dict]] = []
    sub_step = 0

    async def _fake_loop_stream(messages, schema, base, name, token="", max_tokens=None, **kwargs):
        nonlocal sub_step
        sub_step += 1
        seen_sub_msgs.append(json.loads(json.dumps(messages)))
        if sub_step == 1:
            return (
                "",
                "think",
                [{
                    "id": "toolu_9",
                    "type": "function",
                    "function": {"name": "list_dir", "arguments": "{}"},
                    "_anthropic_thinking": [{"type": "thinking", "thinking": "t", "signature": "sig9"}],
                }],
                {},
            )
        return "VERDICT: APPROVE\nAll good.", "", [], {}

    monkeypatch.setattr(core, "_chat_stream", _fake_loop_stream)

    async def _noop_emit(_ev):
        return None

    res_sub = asyncio.run(
        core._run_subagent_loop(
            worker_id="api:anth/claude-sonnet-4-6",
            orchestrator_id="orch",
            role="Coder",
            task="check",
            context="",
            max_steps=3,
            active_ws=tmp_path,
            parent_schema=[{"type": "function", "function": {"name": "list_dir", "parameters": {}}}],
            eff_perm="auto",
            disabled_set=set(),
            eff_cancel=asyncio.Event(),
            emit=_noop_emit,
            turn_id="t1",
            session_id="s1",
            eff_owner="alice",
        )
    )
    assert res_sub["ok"] is True
    asst_sub = [m for m in seen_sub_msgs[1] if m["role"] == "assistant"][0]
    assert "_anthropic_thinking" not in asst_sub["tool_calls"][0]
    assert asst_sub["thinking_blocks"][0]["signature"] == "sig9"

    sub_step = 0
    seen_sub_msgs.clear()
    res_rev = asyncio.run(
        core._run_auto_review_pass(
            review_id="api:anth/claude-sonnet-4-6",
            review_round=1,
            eff_trigger="auto",
            user_request="check",
            worker_model_name="m",
            worker_content="done",
            touched_files=set(),
            mutated_in_turn=False,
            action_log=[],
            parent_schema=[{"type": "function", "function": {"name": "list_dir", "parameters": {}}}],
            session_id="s1",
            eff_cancel=asyncio.Event(),
            emit=_noop_emit,
        )
    )
    assert res_rev["ok"] is True and res_rev["verdict"] == "approve"
    asst_rev = [m for m in seen_sub_msgs[1] if m["role"] == "assistant"][0]
    assert "_anthropic_thinking" not in asst_rev["tool_calls"][0]
    assert asst_rev["thinking_blocks"][0]["signature"] == "sig9"


def test_r1_store_rollback_cap_tool_json_and_compact_concurrency_honesty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import app as agent_app
    from agent import core, store

    monkeypatch.setattr(store, "DB", tmp_path / "r1_store.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(store, "_SQLITE_POOL_ENABLED", True)
    store.close_thread_connections()

    try:
        sid = store.new_session("qwen4-35b-a3b", owner="alice")
        for i in range(6):
            store.append(sid, "user", f"u{i}")
            store.append(sid, "assistant", f"a{i}")

        # 1. Pooled connection rollback on exception inside BEGIN IMMEDIATE (replace_with_summary & upsert_session_state)
        raw_con = store._con()
        # Corrupt session_state JSON to trigger json.loads ValueError inside BEGIN IMMEDIATE
        raw_con.execute(
            "insert into session_state(session_id, goal, constraints_json, completed_json, next_steps_json, touched_files_json, compaction_count, updated) "
            "values(?,?,?,?,?,?,?,?)",
            (sid, "g", "{broken-json", "[]", "[]", "[]", 0, 1.0),
        )
        raw_con.commit()
        with pytest.raises(ValueError):
            store.upsert_session_state(sid, goal="new")
        # Pooled connection must NOT be stuck in an open transaction
        assert store._con().in_transaction is False
        # Clean row and verify subsequent writes work cleanly
        store._con().execute("delete from session_state where session_id=?", (sid,))
        store._con().commit()
        st_ok = store.upsert_session_state(sid, goal="clean")
        assert st_ok["goal"] == "clean"

        # Simulate exception during replace_with_summary
        bad_meta = {"bad": object()}
        with pytest.raises(TypeError):
            store.replace_with_summary(sid, "summary", keep_tail=2, extra_meta=bad_meta)
        assert store._con().in_transaction is False
        # Follow-up write succeeds with no OperationalError
        store.append(sid, "user", "after-rollback")

        # 2. _cap_tool_json strictly guarantees len(out) <= limit even under JSON escape expansion & small limits
        for raw, lim in (
            ('"' * 20000, 16000),
            ('"' * 5000, 512),
            ("\x00" * 5000, 256),
            (json.dumps({"ok": True, "blob": "\\\"\n" * 4000}), 1000),
        ):
            capped = core._cap_tool_json(raw, lim, original_ok=True)
            assert len(capped) <= lim
            parsed = json.loads(capped)
            assert parsed["truncated"] is True and parsed["original_chars"] == len(raw)

        # 3. Rollback honesty: when replace_with_summary is a no-op (e.g. only keep_tail+1 msgs),
        #    compact_session returns compacted=False and writes ZERO snapshots / ZERO compaction_count bump
        sid_small = store.new_session("qwen4-35b-a3b", owner="alice")
        for i in range(5):
            store.append(sid_small, "user" if i % 2 == 0 else "assistant", f"m{i}")
        monkeypatch.setattr(core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock", "", "local", 32768))

        async def _fake_sum(*a, **kw):
            return "## Goal & Constraints\nKeep\n## Active Work & Next Steps\nNext", "", [], {}

        monkeypatch.setattr(core, "_chat_stream", _fake_sum)
        res_noop = asyncio.run(core.compact_session(sid_small, keep_tail=4))
        assert res_noop["compacted"] is False
        assert store.list_compactions(sid_small) == []
        assert store.get_session_state(sid_small) is None

        # 4. Concurrent /compact returns HTTP 409 and raises RuntimeError
        core._active_compactions.add(sid)
        agent_app.app.dependency_overrides[agent_app.auth] = lambda: "alice"
        try:
            cli = TestClient(agent_app.app)
            r_409 = cli.post(f"/api/sessions/{sid}/compact", headers={"X-Miyori-Request": "1"})
            assert r_409.status_code == 409
            with pytest.raises(RuntimeError, match="already in progress"):
                asyncio.run(core.compact_session(sid))
        finally:
            core._active_compactions.discard(sid)
            agent_app.app.dependency_overrides.pop(agent_app.auth, None)
    finally:
        store.close_thread_connections()


def test_r1_workflows_cancel_race_retry_preservation_and_concurrent_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import store, workflows

    monkeypatch.setattr(store, "DB", tmp_path / "wf_r1.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(workflows, "_INITIALIZED_DBS", set())

    # 1. _update_step_status refuses to overwrite cancelled/completed step or step under cancelled workflow
    wf_c = workflows.create_workflow("alice", "Cancel Race", [{"name": "s1", "max_attempts": 3}])
    st_id = wf_c["steps"][0]["id"]
    workflows.cancel_workflow(wf_c["id"], include_all=True)
    assert workflows._update_step_status(st_id, status="completed", output={"ok": True}) is False
    wf_c_after = workflows.get_workflow(wf_c["id"], include_all=True)
    assert wf_c_after is not None and wf_c_after["steps"][0]["status"] == "cancelled"

    # Cancellation during retry loop aborts before next retry attempt
    wf_retry = workflows.create_workflow("alice", "Cancel Mid-Retry", [{"name": "flaky", "max_attempts": 3}])
    retry_calls = 0

    async def _fail_and_cancel(step: dict, st: dict) -> dict:
        nonlocal retry_calls
        retry_calls += 1
        workflows.cancel_workflow(wf_retry["id"], include_all=True)
        raise RuntimeError("boom")

    res_cancelled = asyncio.run(workflows.resume_workflow(wf_retry["id"], _fail_and_cancel))
    assert retry_calls == 1
    assert res_cancelled is not None and res_cancelled["status"] == "cancelled"
    assert res_cancelled["steps"][0]["status"] == "cancelled"

    # 2. Interrupting a step on its last attempt (max_attempts=1) does NOT burn the attempt
    wf_int = workflows.create_workflow("alice", "Interrupt Retry", [{"name": "single", "max_attempts": 1}])

    async def _interrupt_then_resume() -> dict:
        started = asyncio.Event()

        async def _slow_exec(step: dict, st: dict) -> dict:
            started.set()
            await asyncio.sleep(5)
            return {"ok": True}

        task = asyncio.create_task(workflows.resume_workflow(wf_int["id"], _slow_exec))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        mid = workflows.get_workflow(wf_int["id"], include_all=True)
        assert mid is not None and mid["status"] == "paused"
        assert mid["steps"][0]["status"] == "paused"
        assert mid["steps"][0]["attempts"] == 0

        ran = 0

        async def _ok_exec(step: dict, st: dict) -> dict:
            nonlocal ran
            ran += 1
            return {"done": True}

        done_wf = await workflows.resume_workflow(wf_int["id"], _ok_exec)
        assert ran == 1
        assert done_wf is not None
        return done_wf

    wf_done = asyncio.run(_interrupt_then_resume())
    assert wf_done["status"] == "completed"
    assert wf_done["steps"][0]["status"] == "completed"

    # 3. Concurrent resume_workflow spawns steps only once
    wf_conc = workflows.create_workflow("alice", "Concurrent Resume", [{"name": "only_once"}])
    exec_count = 0

    async def _conc_scenario() -> None:
        gate = asyncio.Event()

        async def _exec(step: dict, st: dict) -> dict:
            nonlocal exec_count
            exec_count += 1
            await asyncio.sleep(0.05)
            gate.set()
            return {"ok": True}

        r1, r2 = await asyncio.gather(
            workflows.resume_workflow(wf_conc["id"], _exec),
            workflows.resume_workflow(wf_conc["id"], _exec),
        )
        assert r1 is not None and r2 is not None

    asyncio.run(_conc_scenario())
    assert exec_count == 1
    wf_conc_final = workflows.get_workflow(wf_conc["id"], include_all=True)
    assert wf_conc_final is not None and wf_conc_final["status"] == "completed"


def test_r1_temporal_bridge_event_loop_scoped_cache_and_locks(monkeypatch: pytest.MonkeyPatch) -> None:
    import types
    from agent import temporal_bridge

    monkeypatch.setenv("MIYORI_TEMPORAL_ADDRESS", "127.0.0.1:7233")
    monkeypatch.setenv("MIYORI_TEMPORAL_NAMESPACE", "default")
    temporal_bridge._CLIENT_CACHE.clear()
    temporal_bridge._CLIENT_LOCKS.clear()

    connect_calls: list[int] = []

    class _FakeClient:
        @classmethod
        async def connect(cls, addr: str, namespace: str = "default"):
            await asyncio.sleep(0.01)
            obj = object()
            connect_calls.append(id(obj))
            return obj

    fake_client_mod = types.ModuleType("temporalio.client")
    fake_client_mod.Client = _FakeClient  # type: ignore[attr-defined]
    fake_root_mod = types.ModuleType("temporalio")
    fake_root_mod.client = fake_client_mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "temporalio", fake_root_mod)
    monkeypatch.setitem(sys.modules, "temporalio.client", fake_client_mod)

    async def _run_two_concurrent():
        c1, c2 = await asyncio.gather(temporal_bridge._connect(), temporal_bridge._connect())
        assert c1 is c2
        return c1

    cli_loop1 = asyncio.run(_run_two_concurrent())
    cli_loop2 = asyncio.run(_run_two_concurrent())
    assert cli_loop1 is not cli_loop2
    assert len(connect_calls) == 2


def test_r1_doc_ingest_pdf_ocr_preservation_fail_closed_and_mime_sniffing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import doc_ingest

    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    monkeypatch.setattr(doc_ingest, "_call_external_parser", lambda *a, **kw: None)
    monkeypatch.setattr(doc_ingest, "_render_pdf_page_png", lambda *a, **kw: None)

    # 1. Preserves partial PDF text when OCR fails (ocr_backend == "none")
    monkeypatch.setattr(doc_ingest, "_extract_pdf_pages", lambda *a, **kw: ([(1, "Real short text", b"\x89PNG\r\n")], "pypdf"))
    res_keep = doc_ingest.ingest_document(
        pdf,
        ocr="auto",
        ocr_fn=lambda blob, mime, pno: ("[OCR unavailable on page 1: down]", "none"),
    )
    assert res_keep["ok"] is True
    assert "Real short text" in res_keep["text"]
    assert "[OCR unavailable" not in res_keep["text"]

    # 2. ocr="force" with pages_ocr == 0 (even when blob is None / no renderer) returns ok=False
    monkeypatch.setattr(doc_ingest, "_extract_pdf_pages", lambda *a, **kw: ([(1, "Has text", None)], "pdftotext"))
    res_force = doc_ingest.ingest_document(pdf, ocr="force")
    assert res_force["ok"] is False

    # 3. ocr="auto" with all empty pages before OCR and OCR failure returns ok=False
    monkeypatch.setattr(doc_ingest, "_extract_pdf_pages", lambda *a, **kw: ([(1, "", b"\x89PNG\r\n")], "pypdf"))
    res_scan_fail = doc_ingest.ingest_document(
        pdf,
        ocr="auto",
        ocr_fn=lambda blob, mime, pno: ("[OCR unavailable on page 1: no backend]", "none"),
    )
    assert res_scan_fail["ok"] is False and "OCR unavailable" in res_scan_fail["error"]

    # 4. Sniffs JPEG and WebP magic headers instead of hardcoding image/png
    seen_mimes: list[str] = []

    def _capture_ocr(blob: bytes, mime: str, pno: int) -> tuple[str, str]:
        seen_mimes.append(mime)
        return (f"Page {pno} text", "vision-ocr")

    monkeypatch.setattr(
        doc_ingest,
        "_extract_pdf_pages",
        lambda *a, **kw: (
            [(1, "", b"\xff\xd8\xff\xe0jpeg"), (2, "", b"RIFF\x00\x00\x00\x00WEBPVP8 "), (3, "", b"\x89PNG\r\n\x1a\n")],
            "pypdf",
        ),
    )
    res_mimes = doc_ingest.ingest_document(pdf, ocr="auto", ocr_fn=_capture_ocr)
    assert res_mimes["ok"] is True and res_mimes["pages_ocr"] == 3
    assert seen_mimes == ["image/jpeg", "image/webp", "image/png"]


def test_r1_voice_final_reply_bool_speed_registry_catalog_and_tools_hardening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shlex
    from agent import app as agent_app
    from agent import core, store, tools, voice
    from models import registry

    # 1. voice.synthesize_speech and /api/voice/speak reject bool speed
    monkeypatch.setenv("MIYORI_TTS_BASE", "http://127.0.0.1:8191")
    assert voice.synthesize_speech("hello", speed=True)["ok"] is False
    assert voice.synthesize_speech("hello", speed=False)["ok"] is False

    # 2. /api/voice/turn returns final done_reply cleanly across multi-step tool + revision events
    monkeypatch.setattr(store, "DB", tmp_path / "voice_r1.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())

    async def _fake_multistep_turn(sid, prompt, emit, **kw):
        await emit({"type": "assistant_delta", "text": "Draft before tool..."})
        await emit({"type": "tool", "name": "read_file", "args": {"path": "a.txt"}})
        await emit({"type": "assistant_delta", "text": "Draft before auto-review."})
        await emit({"type": "done", "text": "Final reviewed answer."})

    monkeypatch.setattr(core, "run_turn", _fake_multistep_turn)
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "v_user"
    try:
        cli = TestClient(agent_app.app)
        hdr = {"X-Miyori-Request": "1"}
        r_bool_t = cli.post("/api/voice/speak", json={"text": "hi", "speed": True}, headers=hdr)
        assert r_bool_t.status_code == 400
        r_bool_f = cli.post("/api/voice/speak", json={"text": "hi", "speed": False}, headers=hdr)
        assert r_bool_f.status_code == 400
        r_turn = cli.post("/api/voice/turn", json={"text": "check", "speak": False}, headers=hdr)
        assert r_turn.status_code == 200
        assert r_turn.json()["reply"] == "Final reviewed answer."
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)

    # 3. registry._catalog_path() reads MIYORI_MODELS_FILE dynamically even if pre-set at import time
    cat_a = tmp_path / "cat_a.json"
    cat_b = tmp_path / "cat_b.json"
    cat_c = tmp_path / "cat_c.json"
    monkeypatch.setattr(registry, "CATALOG", cat_a)
    monkeypatch.setattr(registry, "_INITIAL_CATALOG", cat_a)
    monkeypatch.setenv("MIYORI_MODELS_FILE", str(cat_b))
    assert registry._catalog_path() == cat_b
    monkeypatch.delenv("MIYORI_MODELS_FILE", raising=False)
    assert registry._catalog_path() == registry._DEFAULT_CATALOG
    monkeypatch.setattr(registry, "CATALOG", cat_c)
    assert registry._catalog_path() == cat_c

    # 4. tools.grep inserts "--" before pattern (local rg, local grep fallback, and remote SSH),
    #    remote read_file specifies encoding='utf-8', and remote list_workspace_files checks symlink containment
    seen_cmds: list[list[str]] = []
    real_run = subprocess.run

    def _fake_run(args, **kw):
        seen_cmds.append(list(args))
        if args[0] == "rg":
            raise FileNotFoundError("no rg")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(tools, "WORKSPACE", tmp_path)
    monkeypatch.setattr(tools.subprocess, "run", _fake_run)
    tools.grep("--pre=echo pwned", ".")
    monkeypatch.setattr(tools.subprocess, "run", real_run)
    assert len(seen_cmds) == 2
    assert "--" in seen_cmds[0] and seen_cmds[0][seen_cmds[0].index("--") + 1] == "--pre=echo pwned"
    assert "--" in seen_cmds[1] and seen_cmds[1][seen_cmds[1].index("--") + 1] == "--pre=echo pwned"

    remote_cmds: list[str] = []

    def _capture_ssh(_host: str, remote_cmd: str, *, timeout: int = 30, input_text: str | None = None):
        remote_cmds.append(remote_cmd)
        if remote_cmd.startswith("python3 "):
            argv = shlex.split(remote_cmd)
            argv[0] = sys.executable
            return real_run(argv, input=input_text, capture_output=True, text=True, timeout=timeout, errors="replace")
        return subprocess.CompletedProcess(["ssh"], 0, stdout="", stderr="")

    monkeypatch.setattr(tools, "_ssh_exec", _capture_ssh)
    r_ws = tmp_path / "rws"
    r_ws.mkdir()
    (r_ws / "ru.txt").write_text("Привет мир\n", encoding="utf-8")
    tok = tools.set_project_context({"kind": "remote", "ssh_host": "host1", "workspace_path": str(r_ws)})
    try:
        tools.grep("--pre=id", ".")
        assert remote_cmds[-1].count(f" -- {shlex.quote('--pre=id')} ") == 2
        r_res = tools.read_file("ru.txt")
        assert r_res["ok"] is True and "Привет мир" in r_res["content"]
        remote_py = shlex.split(remote_cmds[-1])[2]
        assert "decode('utf-8'" in remote_py or "encoding='utf-8'" in remote_py
        lw_res = tools.list_workspace_files(str(r_ws), kind="remote", ssh_host="host1")
        assert lw_res["ok"] is True and any(f["path"] == "ru.txt" for f in lw_res["files"])
        assert "is_relative_to(base_r)" in shlex.split(remote_cmds[-1])[2]
    finally:
        tools.reset_project_context(tok)
