"""Regression tests for upstreamed EIS gallery management and cancellation sync (PR #5)."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import threading
import time
import types

import pytest

from agent import app as agent_app
from agent import core as agent_core
from agent import store as agent_store


@contextmanager
def _isolated_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str = "eis_test.sqlite"):
    db_path = tmp_path / name
    monkeypatch.setattr(agent_store, "DB", db_path)
    monkeypatch.setattr(agent_store, "_INITIALIZED_DBS", set())
    agent_store.close_thread_connections()
    try:
        yield db_path
    finally:
        agent_store.close_thread_connections()


def _import_eis_srv(monkeypatch: pytest.MonkeyPatch):
    if importlib.util.find_spec("mcp") is None:
        class _DummyFastMCP:
            def __init__(self, *a, **kw) -> None:
                pass

            def tool(self, *a, **kw):
                return lambda fn: fn

            def run(self, *a, **kw) -> None:
                pass

        mcp_pkg = types.ModuleType("mcp")
        mcp_srv = types.ModuleType("mcp.server")
        mcp_fast = types.ModuleType("mcp.server.fastmcp")
        mcp_fast.FastMCP = _DummyFastMCP  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "mcp", mcp_pkg)
        monkeypatch.setitem(sys.modules, "mcp.server", mcp_srv)
        monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", mcp_fast)

    from config.mcp.miyori_mcp import eis_srv
    return eis_srv


def _mock_public_dns(monkeypatch: pytest.MonkeyPatch, eis_srv) -> None:
    monkeypatch.setattr(
        eis_srv.socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [
            (eis_srv.socket.AF_INET, eis_srv.socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )


def test_eis_list_photos_import_remove_bg_site_and_no_clear_all(monkeypatch: pytest.MonkeyPatch) -> None:
    eis_srv = _import_eis_srv(monkeypatch)
    _mock_public_dns(monkeypatch, eis_srv)
    monkeypatch.setenv("EIS_ALLOW_WRITE", "1")
    calls: list[tuple[str, str, dict | None, dict | None]] = []

    def fake_call(method: str, path: str, params=None, payload=None, timeout=None):
        calls.append((method, path, params, payload))
        return True, {"ok": True, "path": path, "payload": payload}

    monkeypatch.setattr(eis_srv, "_call_eis", fake_call)

    # 1. eis_list_product_photos validation + dispatch
    bad_lim = json.loads(eis_srv.eis_list_product_photos(10, offset=0, limit=50))
    assert bad_lim["ok"] is False
    ok_list = json.loads(eis_srv.eis_list_product_photos(10, offset=0, limit=20))
    assert ok_list["ok"] is True
    assert calls[-1][:3] == ("GET", "/products/10/photos", {"offset": 0, "limit": 20})

    # 2. import_site_gallery validates 64-char hex version
    ver = "a" * 64
    bad_ver = json.loads(eis_srv.eis_manage_media("import_site_gallery", product_id=10, site_gallery_version="short"))
    assert bad_ver["ok"] is False
    ok_imp = json.loads(eis_srv.eis_manage_media("import_site_gallery", product_id=10, site_gallery_version=ver))
    assert ok_imp["ok"] is True
    assert calls[-1][1] == "/products/10/site-gallery/import"

    # 3. remove_bg_site validates index, url (strips whitespace), version
    ok_bg = json.loads(
        eis_srv.eis_manage_media(
            "remove_bg_site",
            product_id=10,
            site_photo_index=0,
            site_gallery_url="  https://hard-pro.ru/img/1.jpg  ",
            site_gallery_version=ver,
        )
    )
    assert ok_bg["ok"] is True
    assert calls[-1][1] == "/products/10/site-photo/remove-bg"
    assert calls[-1][3]["url"] == "https://hard-pro.ru/img/1.jpg"

    # Relative MODX path is also accepted by remove_bg_site
    ok_bg_rel = json.loads(
        eis_srv.eis_manage_media(
            "remove_bg_site",
            product_id=10,
            site_photo_index=1,
            site_gallery_url=" /assets/img/1.jpg ",
            site_gallery_version=ver,
        )
    )
    assert ok_bg_rel["ok"] is True
    assert calls[-1][3]["url"] == "/assets/img/1.jpg"

    # 4. clear_site_gallery=True is explicitly refused
    refused = json.loads(
        eis_srv.eis_manage_media("remove_site_gallery", product_id=10, clear_site_gallery=True)
    )
    assert refused["ok"] is False and "not allowed" in refused["error"]


def test_eis_list_photos_non_dict_ok_collision_and_strict_int_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    eis_srv = _import_eis_srv(monkeypatch)
    monkeypatch.setenv("EIS_ALLOW_WRITE", "1")
    ver = "b" * 64

    # Non-dict response must fail cleanly instead of raising TypeError
    monkeypatch.setattr(eis_srv, "_call_eis", lambda *a, **kw: (True, ["unexpected-list"]))
    res_list = json.loads(eis_srv.eis_list_product_photos(10))
    assert res_list["ok"] is False
    assert "non-object" in res_list["error"]

    # ok=False inside dict must fail rather than colliding with ok(**data)
    monkeypatch.setattr(eis_srv, "_call_eis", lambda *a, **kw: (True, {"ok": False, "error": "gallery locked"}))
    res_false = json.loads(eis_srv.eis_list_product_photos(10))
    assert res_false["ok"] is False
    assert "gallery locked" in res_false["error"]

    # ok=True inside dict must not trigger duplicate keyword error
    monkeypatch.setattr(eis_srv, "_call_eis", lambda *a, **kw: (True, {"ok": True, "photos": [{"id": 1}]}))
    res_ok = json.loads(eis_srv.eis_list_product_photos(10))
    assert res_ok["ok"] is True
    assert res_ok["photos"] == [{"id": 1}]

    # Strict int validation rejects bool, float, and non-numeric strings
    for bad in (True, False, "abc", 1.5):
        assert json.loads(eis_srv.eis_list_product_photos(bad))["ok"] is False  # type: ignore[arg-type]
        assert json.loads(eis_srv.eis_list_product_photos(10, limit=bad))["ok"] is False  # type: ignore[arg-type]
        assert json.loads(eis_srv.eis_list_product_photos(10, offset=bad))["ok"] is False  # type: ignore[arg-type]
        assert json.loads(eis_srv.eis_manage_media("delete_eis_media", media_id=bad))["ok"] is False  # type: ignore[arg-type]
        assert json.loads(
            eis_srv.eis_manage_media(
                "remove_bg_site",
                product_id=10,
                site_photo_index=bad,  # type: ignore[arg-type]
                site_gallery_url="/img/1.jpg",
                site_gallery_version=ver,
            )
        )["ok"] is False
        assert json.loads(
            eis_srv.eis_manage_media("import_site_gallery", product_id=bad, site_gallery_version=ver)  # type: ignore[arg-type]
        )["ok"] is False


def test_eis_write_gate_rejects_import_and_remove_bg_site(monkeypatch: pytest.MonkeyPatch) -> None:
    eis_srv = _import_eis_srv(monkeypatch)
    monkeypatch.setenv("EIS_ALLOW_WRITE", "0")
    called = False

    def fail_if_called(*a, **kw):
        nonlocal called
        called = True
        return True, {}

    monkeypatch.setattr(eis_srv, "_call_eis", fail_if_called)
    ver = "c" * 64
    r_imp = json.loads(eis_srv.eis_manage_media("import_site_gallery", product_id=10, site_gallery_version=ver))
    r_bg = json.loads(
        eis_srv.eis_manage_media(
            "remove_bg_site",
            product_id=10,
            site_photo_index=0,
            site_gallery_url="/img/1.jpg",
            site_gallery_version=ver,
        )
    )
    assert r_imp["ok"] is False and "disabled" in r_imp["error"].lower()
    assert r_bg["ok"] is False and "disabled" in r_bg["error"].lower()
    assert called is False


def test_eis_ssrf_validation_and_call_eis_trust_env_and_size_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    eis_srv = _import_eis_srv(monkeypatch)
    monkeypatch.setenv("EIS_ALLOW_WRITE", "1")
    ver = "d" * 64

    with monkeypatch.context() as mp:
        mp.setattr(eis_srv, "_call_eis", lambda *a, **kw: (True, {"ok": True}))

        bad_public_urls = [
            "https://example.com/a\tb.jpg",
            "\thttps://example.com/a.jpg",
            "https://example.com/a\x00b.jpg",
            "https://example.com:0/a.jpg",
            "http://2130706433/a.jpg",
            "http://0x7f000001/a.jpg",
            "http://0177.0.0.1/a.jpg",
            "http://127.1/a.jpg",
            "http://metadata.google.internal/a.jpg",
        ]
        for bad in bad_public_urls:
            clean, err = eis_srv._validate_public_media_url(bad)
            assert clean == "" and err is not None, f"expected rejection for {bad!r}"

        # file://, control chars, protocol-relative, and private absolute URLs blocked in site_gallery_url
        for bad_site in (
            "file:///etc/passwd",
            "javascript:alert(1)",
            "//127.0.0.1/a.jpg",
            "/assets/a\tb.jpg",
            "/assets/a\x00b.jpg",
        ):
            r_rm = json.loads(eis_srv.eis_manage_media("remove_site_gallery", product_id=10, site_gallery_url=bad_site))
            assert r_rm["ok"] is False, f"remove_site_gallery should reject {bad_site!r}"
            r_bg = json.loads(
                eis_srv.eis_manage_media(
                    "remove_bg_site",
                    product_id=10,
                    site_photo_index=0,
                    site_gallery_url=bad_site,
                    site_gallery_version=ver,
                )
            )
            assert r_bg["ok"] is False, f"remove_bg_site should reject {bad_site!r}"

        # remove_bg_site also blocks loopback/private absolute URLs via _validate_public_media_url
        r_priv = json.loads(
            eis_srv.eis_manage_media(
                "remove_bg_site",
                product_id=10,
                site_photo_index=0,
                site_gallery_url="http://127.0.0.1/secret.jpg",
                site_gallery_version=ver,
            )
        )
        assert r_priv["ok"] is False

    # _call_eis must set trust_env=False and enforce streaming size cap
    monkeypatch.setenv("EIS_BASE_URL", "https://eis.example.test")
    monkeypatch.setenv("EIS_AGENT_API_TOKEN", "tok-test")
    monkeypatch.setattr(eis_srv, "_MAX_EIS_RESPONSE_BYTES", 64)
    seen_kwargs: list[dict] = []
    chunks_to_serve: list[bytes] = [b"x" * 40, b"y" * 40, b"z" * 40]
    served_chunks = 0

    class _FakeStreamResp:
        status_code = 200
        headers: dict[str, str] = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_bytes(self):
            nonlocal served_chunks
            for ch in chunks_to_serve:
                served_chunks += 1
                yield ch

    class _FakeStreamClient:
        def __init__(self, *args, **kwargs):
            seen_kwargs.append(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url, params=None, json=None, headers=None):
            return _FakeStreamResp()

    monkeypatch.setattr(eis_srv.httpx, "Client", _FakeStreamClient)
    ok_call, err_msg = eis_srv._call_eis("GET", "/overview")
    assert seen_kwargs and seen_kwargs[-1].get("trust_env") is False
    assert ok_call is False
    assert "byte limit" in str(err_msg)
    assert served_chunks == 2  # stopped before reading 3rd chunk


def test_eis_cancelled_turn_history_notice_receipt_and_chat_schema(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _isolated_db(monkeypatch, tmp_path, "eis_hist.sqlite"):
        sid = agent_store.new_session("qwen4-35b-a3b", owner="admin")
        agent_store.create_turn("turn_cancel_1", sid, "admin", "qwen4-35b-a3b", "trace1")
        agent_store.update_turn("turn_cancel_1", status="cancelled", error="cancelled by client", finished=100.0)

        receipt = agent_core._eis_photo_receipt(
            "mcp__eis__eis_manage_media",
            {"action": "delete_eis_media", "media_id": 77},
            {"ok": True, "content": json.dumps({"ok": True, "media": {"deleted_media_id": 77}})},
        )
        assert receipt == {"action": "delete_eis_media", "confirmed": True, "media_id": 77}

        agent_store.append(sid, "user", "Удали все фото", {"eis_turn_id": "turn_cancel_1"})
        agent_store.append(
            sid,
            "tool",
            '{"ok": true}',
            {"eis_turn_id": "turn_cancel_1", "tool_call_id": "c1", "name": "mcp__eis__eis_manage_media", "eis_photo_result": receipt},
        )
        agent_store.append(sid, "user", "Проверь текущее состояние", {"eis_turn_id": "turn_ok_2"})

        hist = agent_store.history(sid, eis_chat=True)
        assert hist[0] == {"role": "user", "content": "[Запрос ЕИС остановлен.]"}
        assert "deleted_media_id" in hist[1]["content"]
        assert "Удали все фото" not in json.dumps(hist, ensure_ascii=False)
        assert hist[-1] == {"role": "user", "content": "Проверь текущее состояние"}

        chat_in = agent_app.ChatIn(text="hi", cancel_on_disconnect=True)
        assert chat_in.cancel_on_disconnect is True


def test_corrupted_and_non_dict_messages_extra_safe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with _isolated_db(monkeypatch, tmp_path, "corrupt_extra.sqlite") as db_path:
        sid = agent_store.new_session("mock-llm", owner="admin")
        agent_store.append(sid, "user", "valid message", {"eis_turn_id": "t1"})
        with sqlite3.connect(db_path) as con:
            now = time.time()
            for idx, bad_extra in enumerate(("null", "[]", "{bad", "123", "")):
                con.execute(
                    "insert into messages(session_id, role, content, extra, created) values(?,?,?,?,?)",
                    (sid, "assistant" if idx % 2 else "user", f"row-{idx}", bad_extra, now + idx),
                )
            con.commit()

        hist_eis = agent_store.history(sid, eis_chat=True)
        hist_std = agent_store.history(sid, eis_chat=False)
        raw_msgs = agent_store.messages(sid)
        assert len(hist_eis) == 6
        assert len(hist_std) == 6
        assert len(raw_msgs) == 6
        assert all(isinstance(m["extra"], dict) for m in raw_msgs)


def test_cancel_on_disconnect_race_after_eis_reply_saved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with _isolated_db(monkeypatch, tmp_path, "race_reply.sqlite"):
        sid = agent_store.new_session("mock-llm", owner="admin")
        tid = "turn_race_saved_1"

        async def fake_chat_stream(messages, schema, base, name, token="", **kwargs):
            return ("Готово, фото проверены.", "", [], {"prompt_tokens": 5, "completion_tokens": 5})

        monkeypatch.setattr(agent_core, "_chat_stream", fake_chat_stream)
        monkeypatch.setattr(agent_core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

        async def run():
            async def emit(ev: dict) -> None:
                if ev.get("type") == "done":
                    # Simulate disconnect cancellation arriving right as done is emitted
                    assert agent_core.is_turn_reply_saved(tid) is True
                    raise asyncio.CancelledError()

            with pytest.raises(asyncio.CancelledError):
                await agent_core.run_turn(
                    sid,
                    "Проверь фото",
                    emit,
                    "mock-llm",
                    owner="admin",
                    account_profile="eis",
                    turn_id=tid,
                )

        asyncio.run(run())
        turn_row = agent_store.get_turn(tid)
        assert turn_row is not None
        assert turn_row["status"] == "completed"
        assert turn_row["error"] == ""
        hist = agent_store.history(sid, eis_chat=True)
        assert any(m["role"] == "assistant" and "Готово, фото проверены." in m["content"] for m in hist)
        assert not any(m["content"] == "[Запрос ЕИС остановлен.]" for m in hist)

        # Also verify _cleanup_turn_task works on Python 3.10 Task objects without .cancelling()
        async def check_py310_cleanup():
            ev = asyncio.Event()

            class _Py310Task:
                def __init__(self):
                    self.cancelled_called = False

                def done(self):
                    return False

                def cancel(self):
                    self.cancelled_called = True

                def __await__(self):
                    async def _done():
                        return None
                    return _done().__await__()

            fake_task = _Py310Task()
            await agent_app._cleanup_turn_task(fake_task, ev)  # type: ignore[arg-type]
            assert ev.is_set()
            assert fake_task.cancelled_called is True

        asyncio.run(check_py310_cleanup())

        # Verify api_chat SSE generator marks completed on "done" and skips _cleanup_turn_task
        # when cancel_on_disconnect=True and client closes right after receiving "done"
        async def check_api_chat_disconnect_after_done():
            cleanup_called = [False]
            orig_cleanup = agent_app._cleanup_turn_task

            async def spy_cleanup(task, cancel_ev):
                cleanup_called[0] = True
                await orig_cleanup(task, cancel_ev)

            monkeypatch.setattr(agent_app, "_cleanup_turn_task", spy_cleanup)
            monkeypatch.setattr(agent_app, "USER", "admin")
            sid2 = agent_store.new_session("mock-llm", owner="admin")
            done_released = asyncio.Event()

            async def slow_finish_run_turn(session_id, text, emit, model=None, **kw):
                turn_id_arg = kw.get("turn_id") or ""
                if turn_id_arg in agent_core._active_turns:
                    agent_core._active_turns[turn_id_arg]["eis_reply_saved"] = True
                await emit({"type": "done", "text": "saved", "turn_id": turn_id_arg})
                await done_released.wait()

            monkeypatch.setattr(agent_core, "run_turn", slow_finish_run_turn)

            class _FakeReq:
                async def is_disconnected(self):
                    return False

            resp = await agent_app.api_chat(
                _FakeReq(),  # type: ignore[arg-type]
                agent_app.ChatIn(text="hi", session_id=sid2, account_profile="eis", cancel_on_disconnect=True),
                user="admin",
            )
            agen = resp.body_iterator
            chunks = []
            async for chunk in agen:
                chunks.append(chunk)
                if '"type": "done"' in str(chunk):
                    break
            await agen.aclose()
            assert cleanup_called[0] is False
            done_released.set()
            await asyncio.sleep(0.02)

        asyncio.run(check_api_chat_disconnect_after_done())


def test_user_prefs_eis_profile_activates_eis_chat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with _isolated_db(monkeypatch, tmp_path, "prefs_eis.sqlite"):
        agent_store.set_user_prefs("eis_mgr", {"accountProfile": "eis"})
        sid = agent_store.new_session("mock-llm", owner="eis_mgr")

        step = [0]

        async def fake_chat_stream(messages, schema, base, name, token="", **kwargs):
            step[0] += 1
            if step[0] == 1:
                return (
                    "",
                    "",
                    [
                        {
                            "id": "call_del_1",
                            "type": "function",
                            "function": {
                                "name": "mcp__eis__eis_manage_media",
                                "arguments": json.dumps({"action": "delete_eis_media", "media_id": 55}),
                            },
                        }
                    ],
                    {"prompt_tokens": 5, "completion_tokens": 5},
                )
            return ("Удалено.", "", [], {"prompt_tokens": 5, "completion_tokens": 5})

        def fake_tool(name: str, args: dict):
            return {"ok": True, "content": json.dumps({"ok": True, "media": {"deleted_media_id": 55}})}

        monkeypatch.setattr(agent_core, "_chat_stream", fake_chat_stream)
        monkeypatch.setattr(agent_core.tools, "call", fake_tool)
        monkeypatch.setattr(agent_core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

        async def run():
            async def noop_emit(_ev: dict) -> None:
                pass

            # Request passes account_profile="auto", while user_prefs has accountProfile="eis"
            await agent_core.run_turn(
                sid,
                "Удали фото 55",
                noop_emit,
                "mock-llm",
                owner="eis_mgr",
                admin_user="eis_mgr",
                account_profile="auto",
                turn_id="turn_prefs_1",
            )

        asyncio.run(run())
        msgs = agent_store.messages(sid)
        assert msgs
        assert all(m["extra"].get("eis_turn_id") == "turn_prefs_1" for m in msgs)
        tool_msgs = [m for m in msgs if m["role"] == "tool"]
        assert len(tool_msgs) == 1
        assert tool_msgs[0]["extra"].get("eis_photo_result") == {
            "action": "delete_eis_media",
            "confirmed": True,
            "media_id": 55,
        }


def test_eis_chat_locks_serialize_and_release_on_exception(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with _isolated_db(monkeypatch, tmp_path, "eis_locks.sqlite"):
        sid = agent_store.new_session("mock-llm", owner="admin")
        order: list[str] = []
        turn1_entered = asyncio.Event()
        release_turn1 = asyncio.Event()

        async def fake_chat_stream(messages, schema, base, name, token="", **kwargs):
            user_txt = str(messages[-1].get("content") or "")
            if "turn-1" in user_txt:
                order.append("t1_start")
                turn1_entered.set()
                await release_turn1.wait()
                order.append("t1_fail")
                raise ValueError("simulated crash")
            order.append("t2_start")
            return ("turn-2-ok", "", [], {"prompt_tokens": 5, "completion_tokens": 5})

        monkeypatch.setattr(agent_core, "_chat_stream", fake_chat_stream)
        monkeypatch.setattr(agent_core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

        async def run():
            async def noop_emit(_ev: dict) -> None:
                pass

            t1 = asyncio.create_task(
                agent_core.run_turn(sid, "turn-1", noop_emit, "mock-llm", owner="admin", account_profile="eis", turn_id="t_lock_1")
            )
            await turn1_entered.wait()
            t2 = asyncio.create_task(
                agent_core.run_turn(sid, "turn-2", noop_emit, "mock-llm", owner="admin", account_profile="eis", turn_id="t_lock_2")
            )
            await asyncio.sleep(0.05)
            # t2 must not have started while t1 holds _eis_chat_locks
            assert order == ["t1_start"]
            release_turn1.set()
            with pytest.raises(ValueError, match="simulated crash"):
                await t1
            await t2

        asyncio.run(run())
        assert order == ["t1_start", "t1_fail", "t2_start"]
        assert agent_store.get_turn("t_lock_1")["status"] == "failed"
        assert agent_store.get_turn("t_lock_2")["status"] == "completed"


def test_photo_receipts_shielding_emit_cancel_and_subagent_receipts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 1. Receipt extraction + notice rendering for import_site_gallery, attach_url, attach_page_gallery, and trimmed URL
    r_imp = agent_core._eis_photo_receipt(
        "mcp__eis__eis_manage_media",
        {"action": "import_site_gallery", "product_id": 42},
        {"ok": True, "content": json.dumps({"ok": True, "media": {"product_id": 42, "imported_count": 3}})},
    )
    assert r_imp == {"action": "import_site_gallery", "confirmed": True, "product_id": 42, "count": 3}
    assert "42" in agent_store._eis_photo_notice(r_imp)

    r_att = agent_core._eis_photo_receipt(
        "mcp__eis__eis_manage_media",
        {"action": "attach_url", "product_id": 42},
        {"ok": True, "content": json.dumps({"ok": True, "media": {"product_id": 42, "id": 901}})},
    )
    assert r_att == {"action": "attach_url", "confirmed": True, "product_id": 42, "new_id": 901}
    assert "901" in agent_store._eis_photo_notice(r_att)

    r_pg = agent_core._eis_photo_receipt(
        "mcp__eis__eis_manage_media",
        {"action": "attach_page_gallery", "product_id": 42},
        {"ok": True, "content": json.dumps({"ok": True, "media": {"product_id": 42, "attached_count": 2}})},
    )
    assert r_pg == {"action": "attach_page_gallery", "confirmed": True, "product_id": 42, "count": 2}
    assert "42" in agent_store._eis_photo_notice(r_pg)

    r_bg_trim = agent_core._eis_photo_receipt(
        "mcp__eis__eis_manage_media",
        {
            "action": "remove_bg_site",
            "product_id": 42,
            "site_photo_index": 0,
            "site_gallery_url": "  https://hard-pro.ru/1.jpg  ",
        },
        {
            "ok": True,
            "content": json.dumps(
                {"ok": True, "media": {"product_id": 42, "bg_removed": True, "id": 902, "removed_site_url": "https://hard-pro.ru/1.jpg"}}
            ),
        },
    )
    assert r_bg_trim is not None and r_bg_trim["confirmed"] is True and r_bg_trim["new_id"] == 902

    # 2. _call_tool_with_photo_cancel shields import_site_gallery and attach_url
    for act in ("import_site_gallery", "attach_url", "attach_page_gallery"):
        started = threading.Event()
        release = threading.Event()

        def slow_tool(name: str, args: dict):
            started.set()
            release.wait(timeout=2.0)
            return {"ok": True, "content": json.dumps({"ok": True, "media": {"product_id": 10, "id": 333, "imported_count": 1}})}

        monkeypatch.setattr(agent_core.tools, "call", slow_tool)

        async def run_shield():
            task = asyncio.create_task(
                agent_core._call_tool_with_photo_cancel("mcp__eis__eis_manage_media", {"action": act, "product_id": 10})
            )
            while not started.is_set():
                await asyncio.sleep(0.01)
            task.cancel()
            await asyncio.sleep(0.02)
            assert not task.done()
            release.set()
            res, cancelled_flag = await task
            assert cancelled_flag is True
            assert res["ok"] is True

        asyncio.run(run_shield())

    # 3. Receipt is persisted even when emit({"type": "tool_result"}) raises CancelledError
    with _isolated_db(monkeypatch, tmp_path, "emit_cancel_receipt.sqlite"):
        sid = agent_store.new_session("mock-llm", owner="admin")
        tid = "turn_emit_cancel_1"

        async def fake_chat_stream(messages, schema, base, name, token="", **kwargs):
            return (
                "",
                "",
                [
                    {
                        "id": "call_imp_1",
                        "type": "function",
                        "function": {
                            "name": "mcp__eis__eis_manage_media",
                            "arguments": json.dumps({"action": "attach_url", "product_id": 15}),
                        },
                    }
                ],
                {"prompt_tokens": 5, "completion_tokens": 5},
            )

        monkeypatch.setattr(agent_core, "_chat_stream", fake_chat_stream)
        monkeypatch.setattr(
            agent_core.tools,
            "call",
            lambda name, args: {"ok": True, "content": json.dumps({"ok": True, "media": {"product_id": 15, "id": 777}})},
        )
        monkeypatch.setattr(agent_core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

        async def run_emit_cancel():
            async def emit(ev: dict) -> None:
                if ev.get("type") == "tool_result":
                    raise asyncio.CancelledError()

            with pytest.raises(asyncio.CancelledError):
                await agent_core.run_turn(
                    sid,
                    "Добавь фото",
                    emit,
                    "mock-llm",
                    owner="admin",
                    admin_user="admin",
                    account_profile="eis",
                    turn_id=tid,
                )

        asyncio.run(run_emit_cancel())
        hist = agent_store.history(sid, eis_chat=True)
        assert hist[0] == {"role": "user", "content": "[Запрос ЕИС остановлен.]"}
        assert "777" in hist[1]["content"]

    # 4. _run_subagent_loop preserves step-1 EIS photo receipt when cancelled on step 2
    sub_step = [0]

    async def fake_sub_chat(messages, schema, base, name, token="", **kwargs):
        sub_step[0] += 1
        if sub_step[0] == 1:
            return (
                "",
                "",
                [
                    {
                        "id": "sc_1",
                        "type": "function",
                        "function": {
                            "name": "mcp__eis__eis_manage_media",
                            "arguments": json.dumps({"action": "delete_eis_media", "media_id": 88}),
                        },
                    }
                ],
                {"prompt_tokens": 5, "completion_tokens": 5},
            )
        raise asyncio.CancelledError()

    monkeypatch.setattr(agent_core, "_chat_stream", fake_sub_chat)
    monkeypatch.setattr(
        agent_core.tools,
        "call",
        lambda name, args: {"ok": True, "content": json.dumps({"ok": True, "media": {"deleted_media_id": 88}})},
    )
    monkeypatch.setattr(agent_core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

    async def run_sub():
        cancel_ev = asyncio.Event()
        async def noop_emit(_ev: dict) -> None:
            pass

        res = await agent_core._run_subagent_loop(
            worker_id="mock-llm",
            orchestrator_id="mock-orch",
            role="Worker",
            task="delete photo 88 then inspect",
            context="",
            max_steps=4,
            active_ws=tmp_path,
            parent_schema=[],
            eff_perm="auto",
            disabled_set=set(),
            eff_cancel=cancel_ev,
            emit=noop_emit,
            turn_id="t_sub_1",
            session_id="s_sub_1",
            eff_owner="admin",
        )
        assert res["ok"] is False
        assert cancel_ev.is_set()
        receipts = agent_core._eis_photo_receipts("delegate_to_local_agent", {}, res)
        assert receipts == [{"action": "delete_eis_media", "confirmed": True, "media_id": 88}]

    asyncio.run(run_sub())


def test_eis_nondestructive_compaction_checkpoint_and_manual_compact(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _isolated_db(monkeypatch, tmp_path, "eis_compact.sqlite"):
        agent_store.set_user_prefs("eis_admin", {"accountProfile": "eis"})
        sid = agent_store.new_session("mock-llm", owner="eis_admin")
        for i in range(6):
            agent_store.append(sid, "user", f"Запрос {i}: " + ("А" * 400), {"eis_turn_id": f"t_{i}"})
            agent_store.append(sid, "assistant", f"Ответ {i}: " + ("Б" * 400), {"eis_turn_id": f"t_{i}"})
        raw_count_before = len(agent_store.messages(sid, limit=500))
        assert raw_count_before == 12

        summarize_calls = [0]

        async def fake_summarize(older, base, model_name, token, max_ctx, session_state=None):
            summarize_calls[0] += 1
            return (f"Краткая сводка #{summarize_calls[0]} по товарам ЕИС.", [])

        monkeypatch.setattr(agent_core, "_summarize_older", fake_summarize)
        monkeypatch.setattr(agent_core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 3000))

        async def run_auto():
            events: list[dict] = []

            async def emit(ev: dict) -> None:
                events.append(ev)

            hist1 = agent_store.history(sid, eis_chat=True)
            msgs1 = [{"role": "system", "content": "sys"}, *hist1]
            tok = agent_core._TURN_OPTS.set({
                "session_id": sid,
                "preserve_eis_transcript": True,
                "auto_extract_memory": False,
                "auto_compact_threshold": 0.5,
            })
            try:
                compacted1 = await agent_core._auto_compress_if_needed(
                    sid, msgs1, emit, "mock-llm", "http://127.0.0.1:1", "", "", True,
                    owner="eis_admin", allow_legacy=True, api_ctx_max=3000,
                )
                assert len(compacted1) < len(msgs1)
                assert summarize_calls[0] == 1

                # Raw audit transcript in messages table is completely preserved
                assert len(agent_store.messages(sid, limit=500)) == raw_count_before
                ckpt = agent_store.get_eis_compaction_checkpoint(sid)
                assert ckpt is not None and ckpt["upto_message_id"] > 0

                # Next turn loads from checkpoint; auto-compact must NOT re-summarize
                hist2 = agent_store.history(sid, eis_chat=True)
                assert hist2[0]["role"] == "assistant"
                assert "Краткая сводка #1" in hist2[0]["content"]
                assert len(hist2) < len(hist1)
                msgs2 = [{"role": "system", "content": "sys"}, *hist2]
                compacted2 = await agent_core._auto_compress_if_needed(
                    sid, msgs2, emit, "mock-llm", "http://127.0.0.1:1", "", "", True,
                    owner="eis_admin", allow_legacy=True, api_ctx_max=3000,
                )
                assert len(compacted2) == len(msgs2)
                assert summarize_calls[0] == 1
                assert len(agent_store.list_compactions(sid)) == 1
            finally:
                agent_core._TURN_OPTS.reset(tok)

        asyncio.run(run_auto())

        # Manual compact_session also preserves raw EIS transcript via checkpoint
        for i in range(6, 10):
            agent_store.append(sid, "user", f"Запрос {i}", {"eis_turn_id": f"t_{i}"})
            agent_store.append(sid, "assistant", f"Ответ {i}", {"eis_turn_id": f"t_{i}"})
        total_raw = len(agent_store.messages(sid, limit=500))
        assert total_raw == 20

        res = asyncio.run(agent_core.compact_session(sid, model="mock-llm", keep_tail=4))
        assert res["ok"] is True and res["compacted"] is True
        assert len(agent_store.messages(sid, limit=500)) == total_raw
        hist_after = agent_store.history(sid, eis_chat=True)
        assert hist_after[0]["role"] == "assistant"
        assert "[Manual /compact checkpoint]" in hist_after[0]["content"]
        assert len(hist_after) == 5
