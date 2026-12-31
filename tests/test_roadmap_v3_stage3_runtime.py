"""Roadmap v3 Stage 3 tests: message tail/pagination, ctx_index 16 MiB, edit_file cap,
pptx bullets, Jinja role alternation, workflow executor + Temporal worker, voice full TTS,
guarded_get charset resilience, telemetry RuntimeError guard, and EIS catalog filters.
"""
from __future__ import annotations

import asyncio
import base64
import importlib.util
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import httpx
import pytest


def test_store_messages_returns_tail_and_supports_before_id_pagination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import app as agent_app, store

    monkeypatch.setattr(store, "DB", tmp_path / "msgs_tail.sqlite")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    sid = store.new_session("qwen4-35b-a3b", owner="alice")
    for idx in range(260):
        store.append(sid, "user" if idx % 2 == 0 else "assistant", f"m-{idx}")

    tail_200 = store.messages(sid, limit=200)
    assert len(tail_200) == 200
    assert tail_200[0]["content"] == "m-60"
    assert tail_200[-1]["content"] == "m-259"
    assert all("id" in m for m in tail_200)

    older_page = store.messages(sid, limit=50, before_id=tail_200[0]["id"])
    assert len(older_page) == 50
    assert older_page[0]["content"] == "m-10"
    assert older_page[-1]["content"] == "m-59"

    assert store.messages(sid, limit=10, before_id=0) == []
    assert store.messages(sid, limit=10, before_id=-5) == []
    assert len(store.messages(sid, limit=0)) == 1

    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "alice"
    try:
        cli = TestClient(agent_app.app)
        r = cli.get(f"/api/sessions/{sid}/messages?limit=30")
        assert r.status_code == 200
        msgs = r.json()["messages"]
        assert len(msgs) == 30
        assert msgs[0]["content"] == "m-230"
        assert msgs[-1]["content"] == "m-259"

        r_prev = cli.get(f"/api/sessions/{sid}/messages?limit=20&before_id={msgs[0]['id']}")
        assert r_prev.status_code == 200
        prev_msgs = r_prev.json()["messages"]
        assert len(prev_msgs) == 20
        assert prev_msgs[0]["content"] == "m-210"
        assert prev_msgs[-1]["content"] == "m-229"
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)


def test_ctx_index_full_file_edit_file_cap_and_pptx_bullets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import ctx_index, doc_ingest, office_preview, store, tools

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(tools, "WORKSPACE", ws)
    monkeypatch.setattr(store, "DB", tmp_path / "ctx.sqlite")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(ctx_index, "_INITIALIZED_DBS", set())

    # 1. ctx_index indexes beyond 20,000 chars without "1: " line-number prefixes
    big_lines = ["# Section One", "intro text"] + [f"line_{i}_payload " + ("a" * 40) for i in range(600)]
    big_lines.append("# Final Marker Heading")
    big_lines.append("UNIQUE_TAIL_TOKEN_98765")
    big_file = ws / "large_doc.md"
    big_file.write_text("\n".join(big_lines), encoding="utf-8")
    assert big_file.stat().st_size > 25_000

    tok = ctx_index.set_ctx_scope(session_id="s1", owner="alice", allow_legacy=False)
    try:
        idx_res = tools.ctx_index_tool("large_doc.md")
        assert idx_res["ok"] is True
        hits = tools.ctx_search("UNIQUE_TAIL_TOKEN_98765")
        assert hits["ok"] is True
        assert any("UNIQUE_TAIL_TOKEN_98765" in str(h.get("snippet") or "") for h in hits["hits"])
        # Verify heading metadata was preserved (not broken by "1: # Section One")
        h_hits = tools.ctx_search("Final Marker Heading")
        assert any("Final Marker Heading" in str(h.get("heading") or h.get("snippet") or "") for h in h_hits["hits"])

        # Remote SSH ctx_index reads full file cleanly without read_file line numbers
        remote_body = "# Remote Head\n" + ("R" * 24_000) + "\nREMOTE_TAIL_MARKER_42"

        def _fake_ssh(host: str, cmd: str, input_text: str | None = None):
            import json
            return subprocess.CompletedProcess(
                args=["ssh"],
                returncode=0,
                stdout=json.dumps({"kind": "ok", "content": remote_body}),
                stderr="",
            )

        monkeypatch.setattr(tools, "_ssh_exec", _fake_ssh)
        monkeypatch.setattr(tools, "_remote_ctx", lambda: ("remote-host", "/srv/proj"))
        r_idx = tools.ctx_index_tool("notes.md")
        assert r_idx["ok"] is True
        r_hits = tools.ctx_search("REMOTE_TAIL_MARKER_42")
        assert any("REMOTE_TAIL_MARKER_42" in str(h.get("snippet") or "") for h in r_hits["hits"])
        monkeypatch.setattr(tools, "_remote_ctx", lambda: None)
    finally:
        ctx_index.reset_ctx_scope(tok)

    # 2. edit_file enforces _MAX_READ_FILE_BYTES via bounded read (local)
    small_cap_file = ws / "oversize.txt"
    small_cap_file.write_bytes(b"X" * 2048)
    monkeypatch.setattr(tools, "_MAX_READ_FILE_BYTES", 1024)
    ef_res = tools.edit_file("oversize.txt", "X", "Y")
    assert ef_res["ok"] is False
    assert "exceeded" in ef_res["error"]

    # 3. doc_ingest preserves PPTX bullet items stored under "bullet"
    pptx_file = ws / "deck.pptx"
    pptx_file.write_bytes(b"PK\x03\x04stub")
    monkeypatch.setattr(
        office_preview,
        "parse_preview",
        lambda raw, name: {
            "ok": True,
            "slides": [
                {
                    "elements": [
                        {
                            "paragraphs": [
                                {"bullet": "", "runs": [{"text": "Title"}]},
                                {"bullet": "•", "runs": [{"text": "Bullet point one"}]},
                            ]
                        }
                    ]
                }
            ],
        },
    )
    pages, engine = doc_ingest._extract_office_pages(pptx_file)
    assert engine == "pptx-xml"
    assert "- Bullet point one" in pages[0][1]
    assert "Title" in pages[0][1]


def test_compaction_role_alternation_and_openai_message_normalization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import core, store

    # 1. _split_preserving_tool_pairs prefers stepping backward onto user boundary to preserve tail
    items = [
        {"role": "user", "content": "u0"},
        {"role": "assistant", "content": "a0"},
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "u2"},
    ]
    older, tail = core._split_preserving_tool_pairs(items, keep_tail=2)
    assert tail[0]["role"] == "user" and tail[0]["content"] == "u1"
    assert len(older) == 2

    # When no user exists after split, steps back to nearest user with >=2 older msgs
    items_end_asst = [
        {"role": "user", "content": "u0"},
        {"role": "assistant", "content": "a0"},
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
    ]
    older2, tail2 = core._split_preserving_tool_pairs(items_end_asst, keep_tail=1)
    assert tail2[0]["role"] == "user"
    assert len(older2) == 2

    # 2. store.replace_with_summary aligns split onto user turn
    monkeypatch.setattr(store, "DB", tmp_path / "cmp_alt.sqlite")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    sid = store.new_session("qwen4-35b-a3b", owner="alice")
    for role, text in [
        ("user", "u0"),
        ("assistant", "a0"),
        ("user", "u1"),
        ("assistant", "a1"),
        ("user", "u2"),
    ]:
        store.append(sid, role, text)
    res = store.replace_with_summary(sid, "[Manual /compact checkpoint]\nSum", keep_tail=2)
    assert res["compacted"] is True
    after = store.messages(sid)
    assert [m["role"] for m in after] == ["assistant", "user", "assistant", "user"]
    assert after[1]["content"] == "u1"

    # 3. _normalize_openai_messages produces strict system, user, assistant, user alternation
    raw_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "assistant", "content": "[Auto-compact checkpoint]\nSummary"},
        {"role": "assistant", "content": "Legacy second assistant"},
        {"role": "user", "content": "Question 1"},
        {"role": "user", "content": "Question 2"},
    ]
    norm = core._normalize_openai_messages(raw_msgs)
    assert [m["role"] for m in norm] == ["system", "user", "assistant", "user"]
    assert norm[1]["content"] == "[Conversation history checkpoint]"
    assert "Summary" in norm[2]["content"] and "Legacy second assistant" in norm[2]["content"]
    assert "Question 1" in norm[3]["content"] and "Question 2" in norm[3]["content"]
    # Caller list was not mutated
    assert len(raw_msgs) == 5

    # Consecutive assistant where second has tool_calls inserts [Continue] user bridge
    tool_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "assistant", "content": "Summary"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    ]
    norm_tool = core._normalize_openai_messages(tool_msgs)
    assert [m["role"] for m in norm_tool] == ["system", "user", "assistant", "user", "assistant", "tool"]
    assert norm_tool[3]["content"] == "[Continue]"


def test_workflow_resume_executor_shared_state_lock_and_temporal_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import app as agent_app, core, store, workflows

    monkeypatch.setattr(store, "DB", tmp_path / "wf_s3.sqlite")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(workflows, "_INITIALIZED_DBS", set())

    # 1. Concurrent steps safely merge distinct shared_state keys without race
    wf_conc = workflows.create_workflow(
        "alice",
        "Concurrent Merge",
        [{"name": f"s{i}"} for i in range(4)],
        max_concurrency=4,
    )

    async def _conc_exec(step: dict, st: dict) -> dict:
        await asyncio.sleep(0.01)
        st[step["name"]] = "done"
        return {"ok": True, "n": step["name"]}

    merged = asyncio.run(workflows.resume_workflow(wf_conc["id"], executor=_conc_exec, owner="alice"))
    assert merged is not None and merged["status"] == "completed"
    assert all(merged["state"].get(f"s{i}") == "done" for i in range(4))

    # 2. POST /api/workflows/{wf_id}/resume actually executes declarative + prompt steps
    prompt_calls: list[tuple[str, str, str]] = []

    async def _fake_run_turn(sid, text, emit, **kwargs):
        prompt_calls.append((sid, text, str(kwargs.get("owner") or "")))
        await emit({"type": "done", "text": f"Answered: {text}"})

    monkeypatch.setattr(core, "run_turn", _fake_run_turn)
    monkeypatch.setattr(core, "default_model", lambda: "qwen4-35b-a3b")

    wf_api = workflows.create_workflow(
        "alice",
        "API Executable WF",
        [
            {"name": "prep", "input": {"note": "meta-only"}},
            {"name": "ask", "input": {"prompt": "Summarize status"}},
        ],
    )
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "alice"
    try:
        cli = TestClient(agent_app.app)
        r = cli.post(f"/api/workflows/{wf_api['id']}/resume", headers={"X-Miyori-Request": "1"})
        assert r.status_code == 200
        wf_done = r.json()["workflow"]
        assert wf_done["status"] == "completed"
        assert wf_done["steps"][0]["status"] == "completed"
        assert wf_done["steps"][0]["output"]["input"] == {"note": "meta-only"}
        assert wf_done["steps"][1]["status"] == "completed"
        assert wf_done["steps"][1]["output"]["reply"] == "Answered: Summarize status"
        assert len(prompt_calls) == 1 and prompt_calls[0][2] == "alice"
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)

    # 3. default_temporal_step_handler executes step and updates SQLite step status
    wf_tmp = workflows.create_workflow("alice", "Temporal WF", [{"name": "t1", "input": {"prompt": "Ping"}}])
    step_row = wf_tmp["steps"][0]
    t_res = asyncio.run(
        workflows.default_temporal_step_handler(
            {"id": step_row["id"], "workflow_id": wf_tmp["id"], "owner": "alice", "name": "t1", "input": {"prompt": "Ping"}}
        )
    )
    assert t_res["ok"] is True and t_res["reply"] == "Answered: Ping"
    reloaded = workflows.get_workflow(wf_tmp["id"], owner="alice")
    assert reloaded is not None and reloaded["steps"][0]["status"] == "completed"

    # 4. bin/miyori-temporal-worker.py _connect_with_retry retries before succeeding
    worker_path = Path(__file__).resolve().parent.parent / "bin" / "miyori-temporal-worker.py"
    spec = importlib.util.spec_from_file_location("miyori_temporal_worker_test", worker_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    attempts = {"n": 0}

    class _FakeClientCls:
        @staticmethod
        async def connect(address: str, namespace: str = "default"):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise ConnectionError("temporal booting")
            return {"connected": address, "namespace": namespace}

    fake_pkg = type(sys)("temporalio")
    fake_cli_mod = type(sys)("temporalio.client")
    fake_cli_mod.Client = _FakeClientCls
    fake_pkg.client = fake_cli_mod
    monkeypatch.setitem(sys.modules, "temporalio", fake_pkg)
    monkeypatch.setitem(sys.modules, "temporalio.client", fake_cli_mod)

    async def _fast_sleep(_d: float) -> None:
        return None

    monkeypatch.setattr(mod.asyncio, "sleep", _fast_sleep)
    conn = asyncio.run(mod._connect_with_retry("127.0.0.1:7233", "default", check_only=False))
    assert conn == {"connected": "127.0.0.1:7233", "namespace": "default"}
    assert attempts["n"] == 3


def test_voice_full_reply_tts_guarded_get_charset_telemetry_and_eis_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import app as agent_app, catalog_filters as cf, core, eis_catalog, security, store, telemetry

    # 1. /api/voice/turn sends full multi-sentence reply to TTS, not only first sentence
    monkeypatch.setattr(store, "DB", tmp_path / "voice_full.sqlite")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setenv("MIYORI_TTS_BASE", "http://127.0.0.1:8191")
    spoken_inputs: list[str] = []

    def _fake_synth(text: str, **_kwargs):
        spoken_inputs.append(text)
        return {"ok": True, "audio": b"MP3DATA", "media_type": "audio/mpeg", "tts_ms": 5.0}

    async def _fake_turn(sid, text, emit, **_kwargs):
        await emit({"type": "done", "text": "Добрый день! Остаток в Симферополе — 4 пары."})

    monkeypatch.setattr(agent_app.voice_mod, "synthesize_speech", _fake_synth)
    monkeypatch.setattr(core, "run_turn", _fake_turn)
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "alice"
    try:
        cli = TestClient(agent_app.app)
        r = cli.post(
            "/api/voice/turn",
            json={"text": "Наличие", "speak": True},
            headers={"X-Miyori-Request": "1"},
        )
        assert r.status_code == 200
        assert spoken_inputs == ["Добрый день! Остаток в Симферополе — 4 пары."]
        assert base64.b64decode(r.json()["audio_b64"]) == b"MP3DATA"
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)

    # 2. security._decode_http_body handles win-1251 alias and unknown bogus charsets
    cp1251_bytes = "Привет, Крым!".encode("cp1251")
    assert security._decode_http_body(cp1251_bytes, "win-1251") == "Привет, Крым!"
    assert security._decode_http_body(b"plain utf8 text", "nonexistent-bogus-charset") == "plain utf8 text"

    # 3. telemetry._probe_engine survives RuntimeError from default_model / endpoint_info
    monkeypatch.setattr(core, "default_model", lambda: (_ for _ in ()).throw(RuntimeError("no default model")))
    monkeypatch.setattr(telemetry, "model_registry", None)
    eng, raw_stats = telemetry._probe_engine()
    assert eng["online"] is False
    assert raw_stats is None

    # 4. catalog_filters.rules drops out-of-range numbers instead of crashing ValidationError
    f_zero = cf.rules("Перчатки 0 oz, до 0 руб, вешу 600 кг")
    assert f_zero.oz is None and f_zero.max_rub is None and f_zero.weight_kg is None
    f_big = cf.rules("Перчатки 120 oz, до 999000000 руб")
    assert f_big.oz is None and f_big.max_rub is None

    # 5. eis_catalog ordinal follow-up works on Cyrillic / punctuation product names
    prev = {
        "choices": [
            {"model": "Перчатки Hard-Pro (кожа/2026)", "oz": 14, "extra_ignored": "x"},
            {"model": "Перчатки Боксёр_Про", "oz": 16},
        ]
    }
    captured_queries: list[dict] = []

    async def _extract(txt: str):
        return cf.rules(txt)

    async def _read(name: str, args: dict):
        captured_queries.append({"name": name, "args": args})
        return {"items": []}

    ans = asyncio.run(eis_catalog.answer("Покажи первые", prev, _extract, _read))
    assert ans["filters"]["model"] == "Перчатки Hard-Pro (кожа/2026)"
    assert ans["filters"]["oz"] == 14
    assert captured_queries and captured_queries[0]["args"]["q"] == "Перчатки Hard-Pro (кожа/2026)"


def test_stage3_round1_adversarial_fixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import catalog_filters as cf, core, ctx_index, eis_catalog, store, tools, workflows

    monkeypatch.setattr(store, "DB", tmp_path / "r1_s3.sqlite")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(workflows, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(ctx_index, "_INITIALIZED_DBS", set())

    # 1. Fail-closed on empty owner in make_default_executor and default_temporal_step_handler
    with pytest.raises(PermissionError):
        workflows.make_default_executor(owner="", admin_user="admin")
    with pytest.raises(PermissionError):
        asyncio.run(workflows.default_temporal_step_handler({"owner": "", "name": "s1"}))

    # 2. default_temporal_step_handler skips cancelled workflow steps without running executor
    wf_canc = workflows.create_workflow("alice", "Cancelled", [{"name": "s1", "input": {"prompt": "hi"}}])
    step_id = wf_canc["steps"][0]["id"]
    workflows.cancel_workflow(wf_canc["id"], owner="alice")
    res_skip = asyncio.run(
        workflows.default_temporal_step_handler(
            {"id": step_id, "workflow_id": wf_canc["id"], "owner": "alice", "name": "s1", "input": {"prompt": "hi"}}
        )
    )
    assert res_skip["ok"] is False and res_skip.get("cancelled") is True

    # 3. Deepcopy isolates nested dicts/lists in shared_state and prevents failed step leak
    wf_nested = workflows.create_workflow(
        "alice",
        "Nested State",
        [{"name": "fail_step", "max_attempts": 1}, {"name": "ok_step"}],
        max_concurrency=2,
        state={"items": ["init"]},
    )

    async def _nested_exec(step: dict, st: dict) -> dict:
        if step["name"] == "fail_step":
            st["items"].append("leaked")
            raise RuntimeError("boom")
        await asyncio.sleep(0.02)
        st["ok_flag"] = True
        return {"ok": True}

    wf_after = asyncio.run(workflows.resume_workflow(wf_nested["id"], executor=_nested_exec, owner="alice"))
    assert wf_after is not None and wf_after["status"] == "failed"
    assert wf_after["state"]["items"] == ["init"]
    assert wf_after["state"].get("ok_flag") is True

    # 4. ctx_index_tool checks _remote_ctx BEFORE local files, propagates PermissionError, and surfaces SSH errors
    ws = tmp_path / "ws_r1"
    ws.mkdir()
    (ws / "shared.txt").write_text("LOCAL_HOST_SECRET", encoding="utf-8")
    monkeypatch.setattr(tools, "WORKSPACE", ws)
    tok = ctx_index.set_ctx_scope(session_id="s_r1", owner="alice", allow_legacy=False)
    try:
        monkeypatch.setattr(tools, "_remote_ctx", lambda: ("rem-host", "/srv/app"))

        def _ssh_err(_host, _cmd, input_text=None):
            return subprocess.CompletedProcess(args=["ssh"], returncode=255, stdout="", stderr="Permission denied")

        monkeypatch.setattr(tools, "_ssh_exec", _ssh_err)
        r_err = tools.ctx_index_tool("shared.txt")
        assert r_err["ok"] is False and "Permission denied" in r_err["error"]

        def _ssh_ok(_host, _cmd, input_text=None):
            import json
            return subprocess.CompletedProcess(
                args=["ssh"], returncode=0, stdout=json.dumps({"kind": "ok", "content": "REMOTE_ONLY_VALUE"}), stderr=""
            )

        monkeypatch.setattr(tools, "_ssh_exec", _ssh_ok)
        r_rem = tools.ctx_index_tool("shared.txt")
        assert r_rem["ok"] is True
        assert any("REMOTE_ONLY_VALUE" in str(h.get("snippet") or "") for h in tools.ctx_search("REMOTE_ONLY_VALUE")["hits"])
        assert not tools.ctx_search("LOCAL_HOST_SECRET")["hits"]

        # SSH edit_file rejects oversize remote file
        def _ssh_edit_cap(_host, _cmd, input_text=None):
            import json
            return subprocess.CompletedProcess(
                args=["ssh"],
                returncode=0,
                stdout=json.dumps({"ok": False, "error": "file exceeded 1024 byte edit limit"}),
                stderr="",
            )

        monkeypatch.setattr(tools, "_ssh_exec", _ssh_edit_cap)
        r_ed = tools.edit_file("huge.log", "a", "b")
        assert r_ed["ok"] is False and "exceeded" in r_ed["error"]

        # Local PermissionError is returned as error, not indexed as text
        monkeypatch.setattr(tools, "_remote_ctx", lambda: None)
        monkeypatch.setattr(tools, "_resolve", lambda _p: (_ for _ in ()).throw(PermissionError("sandbox denied")))
        r_perm = tools.ctx_index_tool("../secret.env")
        assert r_perm["ok"] is False and "sandbox denied" in r_perm["error"]
    finally:
        ctx_index.reset_ctx_scope(tok)

    # 5. _normalize_openai_messages handles content=None, mid-stream orphaned tool, and unclosed tool_calls
    assert core._merge_msg_content(None, "hello") == "hello"
    assert core._merge_msg_content(None, None) == ""
    tricky = [
        {"role": "system", "content": "sys"},
        {"role": "assistant", "content": "[Auto-compact checkpoint]"},
        {"role": "tool", "tool_call_id": "orphan_1", "content": "stale tool"},
        {"role": "user", "content": "next"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c_unclosed", "type": "function", "function": {"name": "ls", "arguments": "{}"}}]},
        {"role": "user", "content": "follow up"},
    ]
    norm = core._normalize_openai_messages(tricky)
    assert [m["role"] for m in norm] == ["system", "user", "assistant", "user", "assistant", "user"]
    assert all(m.get("role") != "tool" for m in norm)
    assert "tool_calls" not in norm[4] and norm[4]["content"] == "[Tool call interrupted]"

    # 6. EIS invalid bounds returns clarify_filters (never broad search), Cyrillic conflicts(), empty ordinal -> clarify_model
    broad_calls: list[str] = []

    async def _extract(txt: str):
        return cf.rules(txt)

    async def _read(name: str, args: dict):
        broad_calls.append(name)
        return {"items": []}

    bad_ans = asyncio.run(eis_catalog.answer("Перчатки 0 oz до 0 руб", {}, _extract, _read))
    assert bad_ans["action"] == "clarify_filters"
    assert "oz" in bad_ans["conflicts"] and "max_rub" in bad_ans["conflicts"]
    assert broad_calls == []

    # Cyrillic model passes conflicts() when present in text
    assert cf.conflicts("Перчатки Hard-Pro", cf.Filters(model="Перчатки Hard-Pro")) == []

    # Empty/invalid choice model returns clarify_model instead of broad search
    empty_ord = asyncio.run(eis_catalog.answer("Покажи первые", {"choices": [{"model": "   ", "oz": 14}]}, _extract, _read))
    assert empty_ord["action"] == "clarify_model"
    assert broad_calls == []

    # 7. Round 2: partial tool_calls synthesizes missing tool result, foreign tool dropped, trailing unclosed closed
    partial_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "run two"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}},
                {"id": "c2", "type": "function", "function": {"name": "b", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": '{"ok": true}'},
        {"role": "tool", "tool_call_id": "foreign_99", "content": "ignored"},
        {"role": "user", "content": "continue"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "c_tail", "type": "function", "function": {"name": "z", "arguments": "{}"}}],
        },
    ]
    norm2 = core._normalize_openai_messages(partial_msgs)
    tool_ids = [m.get("tool_call_id") for m in norm2 if m.get("role") == "tool"]
    assert tool_ids == ["c1", "c2"]
    assert "tool_calls" not in norm2[-1] and norm2[-1]["content"] == "[Tool call interrupted]"


