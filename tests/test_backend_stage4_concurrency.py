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


def test_mcp_streaming_sse_auto_respawn_url_validation_and_config_locks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import json
    import sys
    import threading
    import time

    from agent import mcp as agent_mcp
    from agent import prompts as agent_prompts
    from agent import providers as agent_providers
    from agent import skills as agent_skills
    from agent import tools as agent_tools

    # 1. MCP HTTP URL validation blocks metadata SSRF in McpServer & load_servers
    with pytest.raises(ValueError):
        agent_mcp.McpServer(name="ssrf", url="http://169.254.169.254/latest/meta-data")
    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps({
            "servers": {
                "bad": {"url": "http://169.254.169.254/mcp"},
                "ok": {"url": "http://127.0.0.1:9199/mcp"},
            }
        }),
        encoding="utf-8",
    )
    loaded = agent_mcp.load_servers(cfg)
    assert [s.name for s in loaded] == ["ok"]

    # 2. Streaming SSE returns immediately on matching id even if server holds stream open
    hold_open = threading.Event()

    class OpenSseHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            rid = req.get("id")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            ev = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": "stream-ok"}]}}
            self.wfile.write(("event: message\ndata: " + json.dumps(ev) + "\n\n").encode("utf-8"))
            self.wfile.flush()
            # Keep the connection open until test signals exit; non-streaming client would hang!
            hold_open.wait(timeout=5.0)

        def do_DELETE(self) -> None:  # noqa: N802
            self.send_response(204)
            self.end_headers()

    http_srv = ThreadingHTTPServer(("127.0.0.1", 0), OpenSseHandler)
    http_th = threading.Thread(target=http_srv.serve_forever, daemon=True)
    http_th.start()
    sse_mcp = agent_mcp.McpServer(
        name="sse_live", url=f"http://127.0.0.1:{http_srv.server_address[1]}/mcp", timeout=3.0
    )
    try:
        t0 = time.perf_counter()
        out = sse_mcp.call("ping", {})
        elapsed = time.perf_counter() - t0
        assert out == {"ok": True, "content": "stream-ok"}
        assert elapsed < 2.0
    finally:
        hold_open.set()
        sse_mcp.stop()
        http_srv.shutdown()
        http_srv.server_close()

    # 3. Dead stdio MCP child auto-respawns on direct call() after reset_circuit() and half_open
    script = tmp_path / "respawn_mcp.py"
    script.write_text(
        "import json, sys\n"
        "for raw in sys.stdin:\n"
        "    raw = raw.strip()\n"
        "    if not raw: continue\n"
        "    req = json.loads(raw)\n"
        "    m = req.get('method'); rid = req.get('id')\n"
        "    if m == 'initialize':\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'protocolVersion':'2025-06-18'}}), flush=True)\n"
        "    elif m == 'notifications/initialized':\n"
        "        continue\n"
        "    elif m == 'tools/list':\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'tools':[{'name':'echo'}]}}), flush=True)\n"
        "    elif m == 'tools/call':\n"
        "        act = (req.get('params') or {}).get('arguments', {}).get('act')\n"
        "        if act == 'die': sys.exit(1)\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'content':[{'type':'text','text':'alive'}]}}), flush=True)\n",
        encoding="utf-8",
    )
    stdio_mcp = agent_mcp.McpServer(name="stdio_respawn", command=sys.executable, args=[str(script)], timeout=2.0)
    stdio_mcp.cb_threshold = 1
    stdio_mcp.cb_cooldown = 0.08
    try:
        stdio_mcp.initialize()
        with pytest.raises(agent_mcp.McpTransportError):
            stdio_mcp.call("echo", {"act": "die"})
        assert stdio_mcp.snapshot()["circuit_state"] == "open"
        # After cooldown, half_open call() auto-respawns the dead stdio child
        time.sleep(0.12)
        assert stdio_mcp.call("echo", {"act": "ok"}) == {"ok": True, "content": "alive"}
        # Kill again, reset_circuit(), and verify direct call() auto-respawns without health_probe
        with pytest.raises(agent_mcp.McpTransportError):
            stdio_mcp.call("echo", {"act": "die"})
        stdio_mcp.reset_circuit()
        assert stdio_mcp.call("echo", {"act": "ok"}) == {"ok": True, "content": "alive"}
    finally:
        stdio_mcp.stop()

    # 4. providers.test_provider_connection preserves concurrent upsert_provider writes
    pfile = tmp_path / "providers.json"
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(pfile))
    agent_providers.upsert_provider({
        "id": "p1",
        "kind": "custom",
        "base": "http://127.0.0.1:18080/v1",
        "protocol": "openai",
        "models": ["old-m"],
    })

    class FakeResp:
        status_code = 200
        text = ""

        def json(self) -> dict:
            return {"data": [{"id": "new-m"}]}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url: str, headers: dict | None = None):
            # Concurrent mutation arrives while the HTTP probe is in flight
            agent_providers.upsert_provider({
                "id": "p2",
                "kind": "custom",
                "base": "http://127.0.0.1:18081/v1",
                "protocol": "openai",
                "models": ["m2"],
            })
            return FakeResp()

    monkeypatch.setattr(agent_providers.httpx, "AsyncClient", FakeAsyncClient)
    probe_res = asyncio.run(agent_providers.test_provider_connection("p1"))
    assert probe_res["ok"] is True and probe_res["models"] == ["new-m"]
    st_after = agent_providers._read_state()
    assert "p2" in st_after["providers"]
    assert st_after["providers"]["p1"]["models"] == ["new-m"]

    # 5. prompts.save_server_prompts thread-safe atomic writes + skills atomic swap & schemas copy + timeout clamp
    pr_file = tmp_path / "prompts.json"
    monkeypatch.setenv("MIYORI_PROMPTS_FILE", str(pr_file))
    errs: list[Exception] = []

    def _save_worker(i: int) -> None:
        try:
            agent_prompts.save_server_prompts(model_prompts={f"m{i}": f"prompt-{i}"})
        except Exception as exc:  # noqa: BLE001
            errs.append(exc)

    threads = [threading.Thread(target=_save_worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert not errs
    assert isinstance(agent_prompts.load_server_prompts()["model_prompts"], dict)

    sdir = tmp_path / "skills"
    (sdir / "alpha").mkdir(parents=True)
    (sdir / "alpha" / "SKILL.md").write_text("---\nname: alpha\ndescription: A\n---\nbody\n", encoding="utf-8")
    monkeypatch.setattr(agent_skills, "SKILLS_DIR", sdir)
    agent_skills.load()
    old_cache = agent_skills._cache
    agent_skills.load()
    assert agent_skills._cache is not old_cache
    assert not hasattr(agent_skills, "write_json")

    copy_schemas = agent_tools.schemas()
    copy_schemas.append({"type": "function", "function": {"name": "rogue"}})
    assert all(s.get("function", {}).get("name") != "rogue" for s in agent_tools.SCHEMA)

    captured_timeout: list[float] = []
    monkeypatch.setattr(
        "agent.devices.dispatch_sync",
        lambda device_id, action, params, **kw: (captured_timeout.append(params.get("timeout")), {"ok": True})[1],
    )
    agent_tools.device_exec("dev1", "run_shell", command="echo hi", timeout=999999.0)
    assert captured_timeout == [300.0]


def test_r1_xml_utf16_dtd_colref_o1_zip_budget_and_streaming_upload_413(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from agent import app as agent_app
    from agent import doc_ingest, office_preview, store

    # 1. UTF-16LE XML DTD/ENTITY bomb rejected in both office_preview and doc_ingest; CDATA allowed
    dtd_u16 = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE foo [<!ENTITY xxe "boom">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>'
    ).encode("utf-16-le")
    u16_buf = io.BytesIO()
    with zipfile.ZipFile(u16_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", dtd_u16)
    res_u16 = office_preview.parse_preview(u16_buf.getvalue(), "u16.docx")
    assert res_u16["ok"] is False and "dtd" in res_u16["error"].lower()
    with pytest.raises(ValueError, match="DTD/entity"):
        doc_ingest._extract_docx_pages(u16_buf.getvalue())

    cdata_buf = io.BytesIO()
    with zipfile.ZipFile(cdata_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t><![CDATA[<!ENTITY literal "safe">]]></w:t></w:r></w:p></w:body></w:document>',
        )
    res_cdata = office_preview.parse_preview(cdata_buf.getvalue(), "cdata.docx")
    assert res_cdata["ok"] is True

    # 2. 200k-char Excel column ref runs in O(1), non-ASCII ref returns None, and cumulative XML budget stops ZIP bombs
    t0 = time.perf_counter()
    assert office_preview._col_ref_to_idx("A" * 200_000 + "1") == office_preview.MAX_SPREADSHEET_COLS
    assert (time.perf_counter() - t0) < 0.2
    assert office_preview._col_ref_to_idx("Я1") is None
    assert office_preview._col_ref_to_idx("123") is None

    monkeypatch.setattr(office_preview, "MAX_TOTAL_XML_BYTES", 2048)
    bomb_buf = io.BytesIO()
    pad = "X" * 800
    with zipfile.ZipFile(bomb_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="S1" sheetId="1" r:id="rId1"/>'
            '<sheet name="S2" sheetId="2" r:id="rId2"/>'
            '<sheet name="S3" sheetId="3" r:id="rId3"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/>'
            '<Relationship Id="rId3" Target="worksheets/sheet3.xml"/>'
            "</Relationships>",
        )
        for idx in (1, 2, 3):
            zf.writestr(
                f"xl/worksheets/sheet{idx}.xml",
                f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f'<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>{pad}</t></is></c></row></sheetData></worksheet>',
            )
    res_budget = office_preview.parse_preview(bomb_buf.getvalue(), "multi.xlsx")
    assert res_budget["ok"] is False and ("limit" in res_budget["error"].lower() or "budget" in res_budget["error"].lower())

    # 3. Streaming/chunked upload without Content-Length exceeding limit returns 413
    monkeypatch.setattr(store, "DB", tmp_path / "chunked_413.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    ws = tmp_path / "ws_chunk"
    ws.mkdir()
    monkeypatch.setattr(agent_app.core, "WORKSPACE", ws, raising=False)
    monkeypatch.setattr(agent_app, "USER", "admin")
    monkeypatch.setattr(agent_app, "PASS", "AdminPass!1")
    monkeypatch.setattr(agent_app, "_MAX_UPLOAD_FILE_BYTES", 256)

    def _chunk_gen():
        yield b"a" * 160
        yield b"b" * 160

    with TestClient(agent_app.app) as cli:
        r_stream = cli.post(
            "/api/workspace/upload?name=stream.txt",
            auth=("admin", "AdminPass!1"),
            headers={"X-Miyori-Request": "1"},
            content=_chunk_gen(),
        )
        assert r_stream.status_code == 413


def test_r1_mcp_stop_concurrent_pipes_half_open_rbac_http_4xx_and_sse_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import sys
    import threading

    from agent import ctx_index, mcp as agent_mcp, store

    # 1. McpServer.stop() while _reader/_stderr are active does not raise ValueError and terminates child
    noisy_script = tmp_path / "noisy_mcp.py"
    noisy_script.write_text(
        "import json, sys, time\n"
        "for raw in sys.stdin:\n"
        "    req = json.loads(raw)\n"
        "    m = req.get('method'); rid = req.get('id')\n"
        "    if m == 'initialize':\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'protocolVersion':'2025-06-18'}}), flush=True)\n"
        "    elif m == 'tools/list':\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'tools':[{'name':'noop'}]}}), flush=True)\n"
        "        sys.stderr.write('ready\\n'); sys.stderr.flush()\n",
        encoding="utf-8",
    )
    stdio_srv = agent_mcp.McpServer(name="noisy", command=sys.executable, args=[str(noisy_script)], timeout=3.0)
    stdio_srv.initialize()
    child = stdio_srv.proc
    assert child is not None and child.poll() is None
    stdio_srv.stop()
    assert stdio_srv.proc is None
    assert child.poll() is not None

    # 2. RBAC failure during expired-open (half_open transition) does NOT strand _half_open_in_flight
    monkeypatch.setattr(store, "DB", tmp_path / "rbac_ho.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setenv("MIYORI_USER", "admin")
    store.create_user("alice", "AlicePass!1", role="member")
    shell_srv = agent_mcp.McpServer(name="shell", url="http://127.0.0.1:19999/mcp", timeout=1.0)
    shell_srv.cb_cooldown = 0.05
    with shell_srv._state_lock:
        shell_srv._cb_state = "open"
        shell_srv._opened_at = time.monotonic() - 5.0
    tok = ctx_index.set_ctx_scope(owner="alice")
    try:
        with pytest.raises(agent_mcp.McpRpcError, match="admin permission"):
            shell_srv.call("exec", {"cmd": "id"})
        assert shell_srv._half_open_in_flight is False
        assert shell_srv._cb_state == "open"
    finally:
        ctx_index.reset_ctx_scope(tok)
        shell_srv.stop()

    # 3. HTTP 4xx with >4 KiB body stays McpRpcError (circuit stays closed); newline-less SSE >cap raises McpTransportError
    mode = {"kind": "400_big"}

    class CapHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            _ = self.rfile.read(length)
            if mode["kind"] == "400_big":
                self.send_response(400)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"bad-arg-" * 1500)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b"x" * 4096)

        def do_DELETE(self):  # noqa: N802
            self.send_response(204)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), CapHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    http_mcp = agent_mcp.McpServer(
        name="cap_http", url=f"http://127.0.0.1:{srv.server_address[1]}/mcp", timeout=2.0
    )
    http_mcp.cb_threshold = 1
    try:
        with pytest.raises(agent_mcp.McpRpcError):
            http_mcp.call("ping", {})
        assert http_mcp.snapshot()["circuit_state"] == "closed"
        with pytest.raises(agent_mcp.McpRpcError):
            http_mcp.notify("notifications/initialized")

        mode["kind"] = "sse_noline"
        monkeypatch.setattr(agent_mcp, "_MAX_HTTP_RESPONSE_BYTES", 1024)
        with pytest.raises(agent_mcp.McpTransportError, match="exceeded"):
            http_mcp.call("ping", {})
    finally:
        http_mcp.stop()
        srv.shutdown()
        srv.server_close()

    # 4. ToolHive health_probe uses _effective_url so it does NOT kill/recreate initialized workload
    thv_srv = agent_mcp.McpServer(name="thv_test", sandbox="toolhive", image="example/mcp:1")
    thv_srv._thv_url = "http://127.0.0.1:19991/mcp"
    thv_srv._initialized = True
    stop_calls: list[int] = []
    monkeypatch.setattr(thv_srv, "stop", lambda: stop_calls.append(1))
    monkeypatch.setattr(thv_srv, "request", lambda m, p, timeout=5.0: {"tools": [{"name": "ok"}]})
    snap = thv_srv.health_probe(timeout=1.0)
    assert snap["probe_ok"] is True
    assert stop_calls == []


def test_r1_devices_revoke_owner_unblocks_and_docs_srv_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import importlib
    import sys
    import threading
    import types

    from agent import devices, store

    # 1. revoke_owner_devices() unblocks active dispatch_sync immediately
    monkeypatch.setattr(store, "DB", tmp_path / "dev_revoke_r1.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(devices, "_INITIALIZED_DBS", set())
    pair = devices.create_pairing("alice", name_hint="Laptop")
    dev = devices.complete_pairing(pair["code"], name="Laptop", capabilities=["list_dir"])

    result_box: dict[str, object] = {}

    def _run_dispatch():
        t0 = time.perf_counter()
        result_box["res"] = devices.dispatch_sync(dev["id"], "list_dir", {}, owner="alice", timeout=10.0)
        result_box["elapsed"] = time.perf_counter() - t0

    th = threading.Thread(target=_run_dispatch, daemon=True)
    th.start()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        with devices._BROKER_LOCK:
            if any(e.get("device_id") == dev["id"] for e in devices._INFLIGHT.values()):
                break
        time.sleep(0.01)

    revoked_count = devices.revoke_owner_devices("alice")
    th.join(timeout=2.0)
    assert revoked_count == 1
    assert result_box["res"] == {"ok": False, "error": "device revoked"}
    assert float(result_box["elapsed"]) < 1.5

    # 2. docs_srv symlink escape, is_dir guard, limit clamp, and sub-1-MiB size limit formatting
    class _FakeFastMCP:
        def __init__(self, *args, **kwargs):
            pass

        def tool(self, *args, **kwargs):
            return lambda fn: fn

        def run(self, *args, **kwargs):
            pass

    mcp_mod = types.ModuleType("mcp")
    srv_mod = types.ModuleType("mcp.server")
    fast_mod = types.ModuleType("mcp.server.fastmcp")
    fast_mod.FastMCP = _FakeFastMCP  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", mcp_mod)
    monkeypatch.setitem(sys.modules, "mcp.server", srv_mod)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fast_mod)

    from config.mcp.miyori_mcp import common as mcp_common
    from config.mcp.miyori_mcp import docs_srv

    importlib.reload(docs_srv)
    ws = tmp_path / "docs_ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (ws / "sub").mkdir()
    (ws / "a.txt").write_text("hello", encoding="utf-8")
    (ws / "b.txt").write_text("world", encoding="utf-8")
    (ws / "escape.txt").write_text("placeholder", encoding="utf-8")
    monkeypatch.setattr(mcp_common, "DEFAULT_WORKSPACE", ws)
    monkeypatch.delenv("DOCS_ROOTS", raising=False)

    # Verify doc_convert rejects directories and formats sub-1-MiB limits cleanly
    conv_dir = json.loads(docs_srv.doc_convert("sub", "out.md", overwrite=True))
    assert conv_dir["ok"] is False and "directory" in conv_dir["error"].lower()

    (ws / "big.txt").write_bytes(b"z" * 1024)
    monkeypatch.setenv("DOCS_MAX_INPUT_BYTES", "512")
    conv_small_lim = json.loads(docs_srv.doc_convert("big.txt", "big.md", overwrite=True))
    assert conv_small_lim["ok"] is False and "512 bytes" in conv_small_lim["error"]

    # Verify doc_list clamps negative/huge limits and skips entries resolving outside root
    clamped_low = json.loads(docs_srv.doc_list(".", limit=-5))
    assert clamped_low["ok"] is True and clamped_low["count"] == 1

    orig_resolve = Path.resolve

    def _escape_resolve(self: Path, strict: bool = False):
        if self.name == "escape.txt":
            return orig_resolve(outside, strict=strict)
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _escape_resolve)
    listed_safe = json.loads(docs_srv.doc_list(".", recursive=True, limit=99999))
    assert listed_safe["ok"] is True
    listed_paths = {e["path"] for e in listed_safe["entries"]}
    assert "escape.txt" not in listed_paths
    assert "a.txt" in listed_paths


def test_r1_multi_loop_mcp_lock_concurrent_rw_and_ctx_pool_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import threading

    from agent import core as agent_core
    from agent import ctx_index, prompts as agent_prompts, providers as agent_providers, store

    # 1. Multi-asyncio.run() calls to init_mcp / mcp_status / mcp_reset work across distinct event loops
    monkeypatch.setattr(agent_core, "MCP_CONFIG", tmp_path / "missing_r1.json")
    agent_core._mcp_servers.clear()
    agent_core._mcp_init_errors.clear()
    agent_core._mcp_ready = False

    r1 = asyncio.run(agent_core.init_mcp())
    r2 = asyncio.run(agent_core.mcp_status(probe=True))
    r3 = asyncio.run(agent_core.mcp_reset("nonexistent"))
    assert r1["servers"] == []
    assert r2["servers"] == []
    assert r3 is None

    # 2. Concurrent providers & prompts read + write stress without PermissionError
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "prov_rw.json"))
    monkeypatch.setenv("MIYORI_PROMPTS_FILE", str(tmp_path / "prom_rw.json"))
    rw_errors: list[Exception] = []

    def _prov_writer(idx: int):
        try:
            for j in range(15):
                agent_providers.upsert_provider({
                    "id": f"p{idx}",
                    "kind": "custom",
                    "base": f"http://127.0.0.1:{18100 + idx}/v1",
                    "protocol": "openai",
                    "models": [f"m-{j}"],
                })
        except Exception as exc:  # noqa: BLE001
            rw_errors.append(exc)

    def _prov_reader():
        try:
            for _ in range(30):
                st = agent_providers._read_state()
                assert isinstance(st["providers"], dict)
        except Exception as exc:  # noqa: BLE001
            rw_errors.append(exc)

    def _prompt_writer(idx: int):
        try:
            for j in range(15):
                agent_prompts.save_server_prompts(model_prompts={f"m{idx}": f"val-{j}"})
        except Exception as exc:  # noqa: BLE001
            rw_errors.append(exc)

    def _prompt_reader():
        try:
            for _ in range(30):
                data = agent_prompts.load_server_prompts()
                assert isinstance(data["model_prompts"], dict)
        except Exception as exc:  # noqa: BLE001
            rw_errors.append(exc)

    workers = [
        threading.Thread(target=_prov_writer, args=(0,)),
        threading.Thread(target=_prov_writer, args=(1,)),
        threading.Thread(target=_prov_reader),
        threading.Thread(target=_prompt_writer, args=(0,)),
        threading.Thread(target=_prompt_writer, args=(1,)),
        threading.Thread(target=_prompt_reader),
    ]
    for w in workers:
        w.start()
    for w in workers:
        w.join(timeout=10.0)
    assert not rw_errors

    # 3. ctx_index.close_thread_connections() cleanup, Qdrant upsert rollback, and cross-owner Qdrant filtering
    db_file = tmp_path / "ctx_r1.db"
    monkeypatch.setattr(store, "DB", db_file)
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(ctx_index, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(store, "_SQLITE_POOL_ENABLED", True)
    ctx_index.close_thread_connections()

    alice_doc = ctx_index.index_text("Alice private vault secret", label="alice.txt", session_id="sA", owner="alice")
    bob_doc = ctx_index.index_text("Bob private vault secret", label="bob.txt", session_id="sB", owner="bob")
    assert getattr(ctx_index._CTX_TLS, "con", None) is not None
    ctx_index.close_thread_connections()
    assert getattr(ctx_index._CTX_TLS, "con", None) is None

    # Qdrant cross-owner hit must be filtered by ctx_sources owner/session scope check
    monkeypatch.setenv("MIYORI_QDRANT_URL", "http://127.0.0.1:6333")
    monkeypatch.setattr(
        ctx_index,
        "_qdrant_search",
        lambda *_a, **_kw: [
            (0.99, {"source_id": bob_doc["source_id"], "chunk_idx": 0, "label": "bob.txt", "body": "Bob private vault secret"}),
            (0.80, {"source_id": alice_doc["source_id"], "chunk_idx": 0, "label": "alice.txt", "body": "Alice private vault secret"}),
        ],
    )
    res_scope = ctx_index.search("secret", session_id="sA", owner="alice", embed_fn=lambda xs: [[0.5, 0.5] for _ in xs])
    sids = {h["source_id"] for h in res_scope["hits"]}
    assert bob_doc["source_id"] not in sids
    assert alice_doc["source_id"] in sids

    # If _qdrant_upsert raises, index_text cleans up newly inserted SQLite rows cleanly
    monkeypatch.setattr(ctx_index, "_qdrant_upsert", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("dim mismatch")))
    before_sources = ctx_index.stats(owner="alice")["sources"]
    with pytest.raises(RuntimeError, match="dim mismatch"):
        ctx_index.index_text("Should rollback on qdrant error", label="fail.txt", session_id="sA", owner="alice", embed_fn=lambda xs: [[0.1, 0.2] for _ in xs])
    assert ctx_index.stats(owner="alice")["sources"] == before_sources
    store.close_thread_connections()
    assert getattr(ctx_index._CTX_TLS, "con", None) is None
