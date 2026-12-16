"""Tests for pure-stdlib Office/CSV/ZIP preview parser and workspace API route."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from agent import app as agent_app
from agent.office_preview import parse_preview


def _build_sample_pptx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "ppt/presentation.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
                xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>
  <p:sldSz cx="12192000" cy="6858000"/>
</p:presentation>""",
        )
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>
</Relationships>""",
        )
        zf.writestr(
            "ppt/slides/slide1.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
       xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
  <p:cSld>
    <p:bg><p:bgPr><a:solidFill><a:srgbClr val="EAF2F8"/></a:solidFill></p:bgPr></p:bg>
    <p:spTree>
      <p:sp>
        <p:spPr>
          <a:xfrm><a:off x="609600" y="457200"/><a:ext cx="10972800" cy="914400"/></a:xfrm>
        </p:spPr>
        <p:txBody>
          <a:p>
            <a:pPr algn="ctr"/>
            <a:r><a:rPr sz="4000" b="1"><a:solidFill><a:srgbClr val="1F4E79"/></a:solidFill></a:rPr><a:t>Котики зимой</a:t></a:r>
          </a:p>
        </p:txBody>
      </p:sp>
      <p:sp>
        <p:spPr>
          <a:xfrm><a:off x="609600" y="1400000"/><a:ext cx="10972800" cy="0"/></a:xfrm>
          <a:prstGeom prst="line"/>
          <a:ln w="25400"><a:solidFill><a:srgbClr val="1F4E79"/></a:solidFill></a:ln>
        </p:spPr>
      </p:sp>
      <p:sp>
        <p:spPr>
          <a:xfrm><a:off x="609600" y="1600000"/><a:ext cx="10972800" cy="1828800"/></a:xfrm>
        </p:spPr>
        <p:txBody>
          <a:p>
            <a:pPr><a:buChar char="❄"/></a:pPr>
            <a:r><a:rPr sz="2000"/><a:t>Спят до 16 часов</a:t></a:r>
          </a:p>
        </p:txBody>
      </p:sp>
      <p:graphicFrame>
        <p:xfrm><a:off x="609600" y="3600000"/><a:ext cx="6096000" cy="1828800"/></p:xfrm>
        <a:graphic><a:graphicData><a:tbl>
          <a:tr><a:tc><a:txBody><a:p><a:r><a:t>Месяц</a:t></a:r></a:p></a:txBody></a:tc><a:tc><a:txBody><a:p><a:r><a:t>Сон</a:t></a:r></a:p></a:txBody></a:tc></a:tr>
          <a:tr><a:tc><a:txBody><a:p><a:r><a:t>Январь</a:t></a:r></a:p></a:txBody></a:tc><a:tc><a:txBody><a:p><a:r><a:t>16 ч</a:t></a:r></a:p></a:txBody></a:tc></a:tr>
        </a:tbl></a:graphicData></a:graphic>
      </p:graphicFrame>
    </p:spTree>
  </p:cSld>
</p:sld>""",
        )
    return buf.getvalue()


def _build_sample_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "word/document.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Отчёт</w:t></w:r></w:p>
    <w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Жирный</w:t></w:r><w:r><w:t> текст</w:t></w:r></w:p>
    <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Колонка</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Значение</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
  </w:body>
</w:document>""",
        )
    return buf.getvalue()


def _build_sample_xlsx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/workbook.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
          xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets><sheet name="Продажи" sheetId="1" r:id="rId1"/></sheets>
</workbook>""",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>""",
        )
        zf.writestr(
            "xl/sharedStrings.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>Товар</t></si><si><t>Цена</t></si></sst>""",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <sheetData>
    <row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>
    <row r="2"><c r="A2" t="inlineStr"><is><t>Корм</t></is></c><c r="C2"><v>450</v></c></row>
  </sheetData>
</worksheet>""",
        )
    return buf.getvalue()


def test_parse_pptx() -> None:
    res = parse_preview(_build_sample_pptx(), "Котики_зимой.pptx")
    assert res["ok"] is True
    assert res["kind"] == "pptx"
    assert len(res["slides"]) == 1
    slide = res["slides"][0]
    assert slide["bg"] == "#EAF2F8"
    types = [el["type"] for el in slide["elements"]]
    assert types == ["shape", "line", "shape", "table"]
    assert slide["elements"][0]["paragraphs"][0]["runs"][0]["text"] == "Котики зимой"
    assert slide["elements"][0]["paragraphs"][0]["runs"][0]["color"] == "#1F4E79"
    assert slide["elements"][2]["paragraphs"][0]["bullet"] == "❄"
    assert slide["elements"][3]["rows"] == [["Месяц", "Сон"], ["Январь", "16 ч"]]


def test_parse_docx_xlsx_csv_zip() -> None:
    docx = parse_preview(_build_sample_docx(), "doc.docx")
    assert docx["ok"] is True and docx["kind"] == "docx"
    assert docx["blocks"][0]["type"] == "heading"
    assert docx["blocks"][0]["level"] == 1
    assert docx["blocks"][1]["runs"][0]["bold"] is True
    assert docx["blocks"][2]["type"] == "table"

    xlsx = parse_preview(_build_sample_xlsx(), "book.xlsx")
    assert xlsx["ok"] is True and xlsx["kind"] == "spreadsheet"
    assert xlsx["sheets"][0]["name"] == "Продажи"
    assert xlsx["sheets"][0]["rows"] == [["Товар", "", "Цена"], ["Корм", "", "450"]]

    csv_res = parse_preview("Имя;Возраст\nБарсик;3\n".encode("utf-8-sig"), "cats.csv")
    assert csv_res["ok"] is True and csv_res["kind"] == "spreadsheet"
    assert csv_res["sheets"][0]["rows"] == [["Имя", "Возраст"], ["Барсик", "3"]]

    zip_res = parse_preview(_build_sample_pptx(), "archive.zip")
    assert zip_res["ok"] is True and zip_res["kind"] == "archive"
    assert zip_res["total"] == 3


def test_api_ws_office_preview(tmp_path: Path, monkeypatch) -> None:
    pptx_path = tmp_path / "Котики_зимой.pptx"
    pptx_path.write_bytes(_build_sample_pptx())
    monkeypatch.setattr(agent_app, "_user_default_workspace", lambda _user: tmp_path)
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "qa_user"
    try:
        client = TestClient(agent_app.app)
        resp = client.get("/api/workspace/office-preview", params={"path": "Котики_зимой.pptx"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["kind"] == "pptx"
        assert data["slides"][0]["bg"] == "#EAF2F8"
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)


def test_api_ws_download_cyrillic_filename(tmp_path: Path, monkeypatch) -> None:
    payload = _build_sample_docx()
    docx_path = tmp_path / "договор_купли_продажи.docx"
    docx_path.write_bytes(payload)
    monkeypatch.setattr(agent_app, "_user_default_workspace", lambda _user: tmp_path)
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "qa_user"
    try:
        client = TestClient(agent_app.app)
        resp = client.get(
            "/api/workspace/file",
            params={"path": "договор_купли_продажи.docx", "download": 1},
        )
        assert resp.status_code == 200
        assert resp.content == payload
        cd = resp.headers.get("content-disposition", "")
        assert cd.isascii()
        assert "filename*=UTF-8''" in cd
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)


def test_user_default_workspace_admin_vs_member(tmp_path: Path, monkeypatch) -> None:
    from agent import store as agent_store

    monkeypatch.setattr(agent_app.core, "WORKSPACE", tmp_path)
    monkeypatch.setattr(
        agent_store,
        "get_user_public",
        lambda username, admin_user="": {
            "username": username,
            "role": "admin" if username == "team" else "member",
        },
    )
    assert agent_app._user_default_workspace("team") == tmp_path.resolve()
    member_ws = agent_app._user_default_workspace("alice")
    assert member_ws == (tmp_path / "users" / "alice" / "scratch").resolve()
