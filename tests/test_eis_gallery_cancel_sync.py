"""Regression tests for upstreamed EIS gallery management and cancellation sync (PR #5)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import types

import pytest

from agent import app as agent_app
from agent import core as agent_core
from agent import store as agent_store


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


def test_eis_list_photos_import_remove_bg_site_and_no_clear_all(monkeypatch: pytest.MonkeyPatch) -> None:
    eis_srv = _import_eis_srv(monkeypatch)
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

    # 3. remove_bg_site validates index, url, version
    ok_bg = json.loads(
        eis_srv.eis_manage_media(
            "remove_bg_site",
            product_id=10,
            site_photo_index=0,
            site_gallery_url="https://hard-pro.ru/img/1.jpg",
            site_gallery_version=ver,
        )
    )
    assert ok_bg["ok"] is True
    assert calls[-1][1] == "/products/10/site-photo/remove-bg"

    # 4. clear_site_gallery=True is explicitly refused
    refused = json.loads(
        eis_srv.eis_manage_media("remove_site_gallery", product_id=10, clear_site_gallery=True)
    )
    assert refused["ok"] is False and "not allowed" in refused["error"]


def test_eis_cancelled_turn_history_notice_receipt_and_chat_schema(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "eis_hist.sqlite"
    monkeypatch.setattr(agent_store, "DB", db_path)
    monkeypatch.setattr(agent_store, "_INITIALIZED_DBS", set())
    agent_store.close_thread_connections()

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
