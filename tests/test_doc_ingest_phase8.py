"""Phase 8 tests: Document Intelligence, OCR, page-accurate citations, and docs_srv."""

from __future__ import annotations

import importlib
import io
import json
import sys
import types
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import ctx_index, doc_ingest, store as agent_store, tools as agent_tools


def _build_multipage_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "word/_rels/document.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>',
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>"
            "<w:p><w:pPr><w:pStyle w:val=\"Heading1\"/></w:pPr><w:r><w:t>Contract Header</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>Clause Alpha on first page.</w:t></w:r><w:r><w:br w:type=\"page\"/></w:r></w:p>"
            "<w:p><w:r><w:t>Clause Omega on second page.</w:t></w:r></w:p>"
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Item</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Price</w:t></w:r></w:p></w:tc></w:tr>"
            "<w:tr><w:tc><w:p><w:r><w:t>Widget</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>990</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
            "</w:body></w:document>",
        )
    return buf.getvalue()


def _build_multisheet_xlsx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            "<sheets>"
            '<sheet name="Revenue" sheetId="1" r:id="rId1"/>'
            '<sheet name="Expenses" sheetId="2" r:id="rId2"/>'
            "</sheets></workbook>",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Quarter</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>Q4</t></is></c></row></sheetData></worksheet>',
        )
        zf.writestr(
            "xl/worksheets/sheet2.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>CloudBudget</t></is></c>'
            '<c r="B1"><v>4200</v></c></row></sheetData></worksheet>',
        )
    return buf.getvalue()


def _build_multislide_pptx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
            '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            '<Override PartName="/ppt/slides/slide2.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide2.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "ppt/presentation.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<p:sldIdLst><p:sldId id="256" r:id="rId1"/><p:sldId id="257" r:id="rId2"/></p:sldIdLst>'
            "</p:presentation>",
        )
        for idx, text in ((1, "SlideOneIntro"), (2, "SlideTwoMilestone")):
            zf.writestr(
                f"ppt/slides/slide{idx}.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld>"
                "</p:sld>",
            )
    return buf.getvalue()


def test_300_page_scan_searchable_with_page_citations(tmp_path: Path, monkeypatch) -> None:
    """Exit criterion: a 300-page scan is searchable with page-accurate citations."""
    monkeypatch.setattr(agent_store, "DB", tmp_path / "ctx.db")
    pdf_path = tmp_path / "scan_300p.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%fake-scan\n")

    fake_pages = [(pno, "", b"PNG") for pno in range(1, 301)]
    monkeypatch.setattr(doc_ingest, "_extract_pdf_pages", lambda *_a, **_kw: (fake_pages, "pypdf"))

    def fake_ocr(_blob: bytes, _mime: str, pno: int) -> tuple[str, str]:
        if pno == 147:
            return ("Annex B specifies calibration_factor_zeta = 42.19.", "paddleocr-http")
        if pno == 300:
            return ("Final signoff_token_omega approved on closing page.", "paddleocr-http")
        return (f"Routine scanned body text for page {pno}.", "paddleocr-http")

    res = doc_ingest.ingest_and_index(
        pdf_path,
        label="scan_300p.pdf",
        ocr="auto",
        owner="alice",
        session_id="s_scan",
        ocr_fn=fake_ocr,
    )
    assert res["ok"] is True
    assert res["pages_total"] == 300
    assert res["pages_ocr"] == 300

    hits_147 = ctx_index.search("calibration_factor_zeta", session_id="s_scan", owner="alice", limit=3)
    assert hits_147["ok"] is True and hits_147["hits"]
    assert ":p.147:" in hits_147["hits"][0]["citation"]

    hits_300 = ctx_index.search("signoff_token_omega", session_id="s_scan", owner="alice", limit=3)
    assert hits_300["ok"] is True and hits_300["hits"]
    assert ":p.300:" in hits_300["hits"][0]["citation"]


def test_mixed_pdf_ocr_modes(tmp_path: Path, monkeypatch) -> None:
    pdf_path = tmp_path / "mixed.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n")
    mixed = [
        (1, "This page already has plenty of native digital text extracted cleanly.", b"IMG1"),
        (2, "", b"IMG2"),
    ]
    monkeypatch.setattr(doc_ingest, "_extract_pdf_pages", lambda *_a, **_kw: (mixed, "pypdf"))
    ocr_calls: list[int] = []

    def fake_ocr(_blob: bytes, _mime: str, pno: int) -> tuple[str, str]:
        ocr_calls.append(pno)
        return (f"OCR text for page {pno}", "vision-ocr")

    auto_res = doc_ingest.ingest_document(pdf_path, ocr="auto", ocr_fn=fake_ocr)
    assert auto_res["ok"] is True
    assert ocr_calls == [2]
    assert auto_res["pages_ocr"] == 1

    ocr_calls.clear()
    force_res = doc_ingest.ingest_document(pdf_path, ocr="force", ocr_fn=fake_ocr)
    assert ocr_calls == [1, 2]
    assert force_res["pages_ocr"] == 2

    ocr_calls.clear()
    off_res = doc_ingest.ingest_document(pdf_path, ocr="off", ocr_fn=fake_ocr)
    assert ocr_calls == []
    assert "[OCR skipped on page 2 (ocr=off)]" in off_res["text"]


def test_office_ingestion_and_citations(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_store, "DB", tmp_path / "ctx.db")

    docx_p = tmp_path / "contract.docx"
    docx_p.write_bytes(_build_multipage_docx())
    res_docx = doc_ingest.ingest_and_index(docx_p, owner="bob", session_id="s1")
    assert res_docx["ok"] is True and res_docx["pages_total"] == 2
    hit = ctx_index.search("Clause Omega", session_id="s1", owner="bob")
    assert hit["hits"] and ":p.2:" in hit["hits"][0]["citation"]

    xlsx_p = tmp_path / "budget.xlsx"
    xlsx_p.write_bytes(_build_multisheet_xlsx())
    res_xlsx = doc_ingest.ingest_and_index(xlsx_p, owner="bob", session_id="s1")
    assert res_xlsx["ok"] is True and res_xlsx["pages_total"] == 2
    hit_x = ctx_index.search("CloudBudget", session_id="s1", owner="bob")
    assert hit_x["hits"] and ":p.2:" in hit_x["hits"][0]["citation"]

    pptx_p = tmp_path / "deck.pptx"
    pptx_p.write_bytes(_build_multislide_pptx())
    res_pptx = doc_ingest.ingest_and_index(pptx_p, owner="bob", session_id="s1")
    assert res_pptx["ok"] is True and res_pptx["pages_total"] == 2
    hit_p = ctx_index.search("SlideTwoMilestone", session_id="s1", owner="bob")
    assert hit_p["hits"] and ":p.2:" in hit_p["hits"][0]["citation"]


def test_external_parser_and_ocr_adapters(tmp_path: Path, monkeypatch) -> None:
    import httpx

    pdf_p = tmp_path / "mineru.pdf"
    pdf_p.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setenv("MIYORI_DOC_PARSER_URL", "http://127.0.0.1:9901/parse")

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **_kwargs):
            if "9901" in url:
                return _FakeResp(200, {"backend": "mineru", "pages": [{"page": 1, "markdown": "MinerU p1"}, {"page": 2, "markdown": "MinerU p2"}]})
            if "9902" in url:
                return _FakeResp(200, {"text": "PaddleOCR line"})
            return _FakeResp(200, {"choices": [{"message": {"content": "Vision OCR text"}}]})

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    parsed = doc_ingest.ingest_document(pdf_p)
    assert parsed["ok"] is True
    assert parsed["backend"] == "mineru"
    assert "--- Page 2 ---\nMinerU p2" in parsed["text"]

    monkeypatch.delenv("MIYORI_DOC_PARSER_URL", raising=False)
    img_p = tmp_path / "scan.png"
    img_p.write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setenv("MIYORI_OCR_URL", "http://127.0.0.1:9902/ocr")
    ocr_p = doc_ingest.ingest_document(img_p)
    assert ocr_p["backend"] == "paddleocr-http" and "PaddleOCR line" in ocr_p["text"]

    monkeypatch.delenv("MIYORI_OCR_URL", raising=False)
    monkeypatch.setenv("MIYORI_OCR_VISION_BASE", "http://127.0.0.1:8003")
    ocr_v = doc_ingest.ingest_document(img_p)
    assert ocr_v["backend"] == "vision-ocr" and "Vision OCR text" in ocr_v["text"]


def test_tools_and_api_docs_ingest(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_store, "DB", tmp_path / "ctx.db")
    ws = tmp_path / "ws"
    ws.mkdir()
    docx_p = ws / "brief.docx"
    docx_p.write_bytes(_build_multipage_docx())

    monkeypatch.setattr(agent_tools, "WORKSPACE", ws)
    tok = ctx_index.set_ctx_scope(session_id="s_tool", owner="alice")
    try:
        res_ctx = agent_tools.ctx_index_tool("brief.docx")
        assert res_ctx["ok"] is True and res_ctx["pages_total"] == 2
        res_doc = agent_tools.REGISTRY["doc_ingest"](path="brief.docx", label="brief_doc")
        assert res_doc["ok"] is True and res_doc["label"] == "brief_doc"
    finally:
        ctx_index.reset_ctx_scope(tok)

    monkeypatch.setattr(agent_app, "_user_default_workspace", lambda _u: ws)
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "alice"
    try:
        client = TestClient(agent_app.app)
        resp = client.post(
            "/api/docs/ingest",
            json={"path": "brief.docx", "label": "api_brief"},
            headers={"X-Miyori-Request": "1"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True and body["pages_total"] == 2

        esc = client.post(
            "/api/docs/ingest",
            json={"path": "../secret.docx"},
            headers={"X-Miyori-Request": "1"},
        )
        assert esc.status_code == 403
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)


def test_docs_srv_parse_and_ocr(tmp_path: Path, monkeypatch) -> None:
    import httpx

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

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(mcp_common, "DEFAULT_WORKSPACE", ws)
    monkeypatch.delenv("DOCS_ROOTS", raising=False)
    img_p = ws / "invoice.png"
    img_p.write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setenv("MEDIA_BASE", "http://127.0.0.1:8003/v1")

    class _FakeResp:
        status_code = 200
        text = "{}"

        def json(self):
            return {"choices": [{"message": {"content": "Total: 1500 RUB"}}]}

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, _url, **_kwargs):
            return _FakeResp()

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    out = docs_srv.doc_ocr("invoice.png")
    assert "--- Page 1 ---" in out
    assert "Total: 1500 RUB" in out

    bad = json.loads(docs_srv.doc_parse("../outside.pdf"))
    assert bad["ok"] is False
