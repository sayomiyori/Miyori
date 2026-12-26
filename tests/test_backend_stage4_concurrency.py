"""Stage 4 backend reliability tests: SQLite pool rollback, event-loop offload, OOM guards, and MCP/config races."""
from __future__ import annotations

import asyncio
from contextlib import closing
import io
import json
from pathlib import Path
import sqlite3
import time
import zipfile

from fastapi.testclient import TestClient
import httpx
import pytest


def test_pooled_sqlite_conn_rolls_back_on_error_and_exact_ctx_purge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import ctx_index, store

    db_file = tmp_path / "pool_s4.db"
    monkeypatch.setattr(store, "DB", db_file)
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(ctx_index, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(store, "_SQLITE_POOL_ENABLED", True)
    store.close_thread_connections()

    # 1. Uncaught failure inside BEGIN IMMEDIATE on _PooledConn must rollback on .close()
    raw_sid = store.new_session("default", owner="alice")
    store.create_turn("dup_turn_1", raw_sid, owner="alice")
    with pytest.raises(sqlite3.IntegrityError):
        with closing(store._con()) as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "insert into turns(id, session_id, owner, model, status, steps, error, started, updated, finished, trace_id) "
                "values('dup_turn_1', ?, 'alice', '', 'working', 0, '', 1, 1, NULL, '')",
                (raw_sid,),
            )
            con.commit()

    # Subsequent BEGIN IMMEDIATE on the same pooled thread connection must succeed cleanly (no open transaction!)
    turn2 = store.create_turn("dup_turn_2", raw_sid, owner="alice")
    assert turn2["id"] == "dup_turn_2"
    store.close_thread_connections()

    # 2. ctx_index.purge(session_id=...) deletes ONLY that session, preserving global user docs (session_id='')
    global_doc = ctx_index.index_text("Important global company handbook", label="handbook.md", session_id="", owner="alice")
    sess_doc = ctx_index.index_text("Temporary session tool output", label="tool:read_file", session_id="sess_1", owner="alice")
    other_doc = ctx_index.index_text("Other session output", label="tool:read_file", session_id="sess_2", owner="alice")

    deleted = ctx_index.purge(owner="alice", session_id="sess_1", allow_legacy=False)
    assert deleted == 1
    assert ctx_index.search("handbook", session_id="sess_2", owner="alice")["hits"][0]["source_id"] == global_doc["source_id"]
    assert ctx_index.search("Other session", session_id="sess_2", owner="alice")["hits"][0]["source_id"] == other_doc["source_id"]
    assert ctx_index.search("Temporary session", session_id="sess_1", owner="alice")["hits"] == []

    # 3. Qdrant stale hits whose source_id was purged from SQLite are filtered out, and dim mismatch raises
    monkeypatch.setenv("MIYORI_QDRANT_URL", "http://127.0.0.1:6333")

    class _DimResp:
        status_code = 200
        content = b'{"result":{"config":{"params":{"vectors":{"size":768}}}}}'

        def json(self):
            return {"result": {"config": {"params": {"vectors": {"size": 768}}}}}

    class _DimCli:
        def get(self, *a, **kw):
            return _DimResp()

    with pytest.raises(RuntimeError, match="dimension mismatch"):
        ctx_index._qdrant_ensure_collection(_DimCli(), "http://127.0.0.1:6333", "miyori_ctx", 1024, {})

    monkeypatch.setattr(
        ctx_index,
        "_qdrant_search",
        lambda *_a, **_kw: [
            (0.99, {"source_id": sess_doc["source_id"], "chunk_idx": 0, "label": "ghost", "body": "purged"}),
            (0.85, {"source_id": global_doc["source_id"], "chunk_idx": 0, "label": "handbook.md", "body": "Important global company handbook"}),
        ],
    )
    res_q = ctx_index.search("handbook", session_id="sess_2", owner="alice", embed_fn=lambda xs: [[0.1, 0.2] for _ in xs])
    found_sids = {h["source_id"] for h in res_q["hits"]}
    assert sess_doc["source_id"] not in found_sids
    assert global_doc["source_id"] in found_sids


def test_devices_schema_init_cache_dynamic_offline_and_async_offload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import app as agent_app
    from agent import devices, store

    monkeypatch.setattr(store, "DB", tmp_path / "dev_s4.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(devices, "_INITIALIZED_DBS", set())

    pair = devices.create_pairing("alice", name_hint="MacBook")
    dev = devices.complete_pairing(pair["code"], name="MacBook", platform="darwin")
    assert dev["status"] == "online"
    assert str((tmp_path / "dev_s4.db").resolve()) in devices._INITIALIZED_DBS

    # Stale last_seen older than ONLINE_TTL_S transitions dynamically to offline
    old_ts = time.time() - (devices.ONLINE_TTL_S + 30.0)
    with closing(devices._con()) as con:
        con.execute("update devices set last_seen=? where id=?", (old_ts, dev["id"]))
        con.commit()
    listed = devices.list_devices(owner="alice")
    assert len(listed) == 1 and listed[0]["status"] == "offline"

    # Polling via HTTP authenticates asynchronously and refreshes device back to online
    with TestClient(agent_app.app) as cli:
        r_poll = cli.get(
            "/api/devices/poll?timeout=0.05",
            headers={"Authorization": f"Bearer {dev['token']}"},
        )
        assert r_poll.status_code == 200
    listed2 = devices.list_devices(owner="alice")
    assert listed2[0]["status"] == "online"


def test_office_oom_entity_bombs_windows_paths_and_app_upload_media_rbac_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent import app as agent_app
    from agent import doc_ingest, office_preview, store

    # 1. Sparse XLSX column bomb (ZZZZZZ1 = 321M cols) does not OOM and marks truncated
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Bomb" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData><row r="1"><c r="A1"><v>42</v></c><c r="ZZZZZZ1"><v>1</v></c></row></sheetData></worksheet>',
        )
    res_xlsx = office_preview.parse_preview(buf.getvalue(), "bomb.xlsx")
    assert res_xlsx["ok"] is True
    assert res_xlsx["sheets"][0]["truncated"] is True
    assert res_xlsx["sheets"][0]["rows"] == [["42"]]

    # 2. XML entity bomb rejected in both office_preview and doc_ingest._extract_docx_pages
    ent_buf = io.BytesIO()
    with zipfile.ZipFile(ent_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>',
        )
    res_ent = office_preview.parse_preview(ent_buf.getvalue(), "evil.docx")
    assert res_ent["ok"] is False and "entity" in res_ent["error"].lower()
    with pytest.raises(ValueError, match="entity"):
        doc_ingest._extract_docx_pages(ent_buf.getvalue())

    # 3. Windows backslash path in CSV preview produces clean basename
    res_csv = office_preview.parse_preview(b"a,b\n1,2\n", r"reports\sales.csv")
    assert res_csv["ok"] is True and res_csv["sheets"][0]["name"] == "sales.csv"

    # 4. Audio classification, .mkv media serving, secondary admin media dir, session ownership, and probe RBAC
    monkeypatch.setattr(store, "DB", tmp_path / "s4_app.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(agent_app.core, "WORKSPACE", ws, raising=False)
    monkeypatch.setattr(agent_app, "USER", "admin")
    monkeypatch.setattr(agent_app, "PASS", "AdminPass!1")
    store.create_user("alice", "AlicePass!1", role="member")
    store.create_user("bob", "BobPass!1", role="member")
    store.create_user("co_admin", "CoAdminPass!1", role="admin")
    assert agent_app._user_media_dir("co_admin") == (ws / "media").resolve()

    mdir = ws / "users" / "alice" / "media"
    mdir.mkdir(parents=True)
    (mdir / "clip.mp3").write_bytes(b"ID3")
    (mdir / "movie.mkv").write_bytes(b"\x1a\x45\xdf\xa3")
    listed = {item["name"]: item for item in agent_app._list_user_media(mdir, results_only=False)}
    assert listed["clip.mp3"]["kind"] == "audio"
    assert listed["movie.mkv"]["kind"] == "video"

    bob_sid = store.new_session("default", owner="bob")
    hdr = {"X-Miyori-Request": "1"}
    with TestClient(agent_app.app) as cli:
        # Member cannot run global MCP probe=true
        assert cli.get("/api/mcp/status?probe=true", auth=("alice", "AlicePass!1")).status_code == 403
        # Member cannot attach workflow or doc ingest to another user's session_id
        r_wf = cli.post(
            "/api/workflows",
            auth=("alice", "AlicePass!1"),
            headers=hdr,
            json={"title": "t", "steps": [{"name": "s1"}], "session_id": bob_sid},
        )
        assert r_wf.status_code == 404
        r_doc = cli.post(
            "/api/docs/ingest",
            auth=("alice", "AlicePass!1"),
            headers=hdr,
            json={"path": "a.txt", "session_id": bob_sid},
        )
        assert r_doc.status_code == 404
        # Early Content-Length cap returns 413 before reading oversized upload
        r_413 = cli.post(
            "/api/workspace/upload?name=big.txt",
            auth=("alice", "AlicePass!1"),
            headers={**hdr, "Content-Length": str(agent_app._MAX_UPLOAD_FILE_BYTES + 1024)},
            content=b"small",
        )
        assert r_413.status_code == 413
