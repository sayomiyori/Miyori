"""Pure-stdlib preview parser for Office (.pptx, .docx, .xlsx), CSV/TSV, and ZIP files."""

from __future__ import annotations

import base64
import csv
import io
import mimetypes
from pathlib import Path
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from xml.parsers import expat
from typing import Any

MAX_XML_BYTES = 8 * 1024 * 1024
MAX_TOTAL_XML_BYTES = 24 * 1024 * 1024
MAX_IMG_BYTES = 2 * 1024 * 1024
MAX_IMAGES = 20
MAX_SPREADSHEET_ROWS = 500
MAX_SPREADSHEET_COLS = 256
MAX_SLIDES = 200
MAX_SHEETS = 50
MAX_ARCHIVE_ENTRIES = 500
EMU_PER_PT = 12700.0

_NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _read_zip_member(
    zf: zipfile.ZipFile,
    name: str,
    limit: int = MAX_XML_BYTES,
    budget: list[int] | None = None,
):
    eff_limit = limit
    if budget is not None:
        if budget[0] <= 0:
            raise ValueError("archive XML total size budget exceeded")
        eff_limit = min(limit, budget[0])
    info = zf.getinfo(name)
    if info.file_size > eff_limit:
        raise ValueError(f"member {name} exceeds size limit ({info.file_size} > {eff_limit})")
    with zf.open(info, "r") as fh:
        data = fh.read(eff_limit + 1)
    if len(data) > eff_limit:
        raise ValueError(f"member {name} exceeds size limit")
    if budget is not None:
        budget[0] -= len(data)
    return data


def parse_xml_bytes(raw: bytes, name: str = "xml"):
    """Parse XML bytes while rejecting DTD and entity declarations in any encoding."""
    check = expat.ParserCreate()

    def _reject_dtd(*_args: Any, **_kwargs: Any):
        raise ValueError(f"XML DTD/entity declarations are not allowed in {name}")

    check.StartDoctypeDeclHandler = _reject_dtd
    check.EntityDeclHandler = _reject_dtd
    check.UnparsedEntityDeclHandler = _reject_dtd
    check.ExternalEntityRefHandler = _reject_dtd
    try:
        check.Parse(raw, True)
    except expat.ExpatError as exc:
        raise ET.ParseError(str(exc)) from exc
    return ET.fromstring(raw)


def _parse_xml(
    zf: zipfile.ZipFile,
    name: str,
    xml_budget: list[int] | None = None,
):
    if name not in zf.namelist():
        return None
    raw = _read_zip_member(zf, name, MAX_XML_BYTES, budget=xml_budget)
    return parse_xml_bytes(raw, name=name)


def _parse_rels(
    zf: zipfile.ZipFile,
    rels_path: str,
    base_dir: str,
    xml_budget: list[int] | None = None,
):
    root = _parse_xml(zf, rels_path, xml_budget=xml_budget)
    if root is None:
        return {}
    out: dict[str, str] = {}
    for rel in root:
        if _local(rel.tag) != "Relationship":
            continue
        rid = rel.attrib.get("Id", "")
        target = rel.attrib.get("Target", "")
        mode = rel.attrib.get("TargetMode", "")
        if not rid or not target or mode == "External":
            continue
        if target.startswith("/"):
            norm = target.lstrip("/")
        else:
            norm = posixpath.normpath(posixpath.join(base_dir, target))
        out[rid] = norm
    return out


def _rels_path_for(member_path: str) -> tuple[str, str]:
    base_dir = posixpath.dirname(member_path)
    fname = posixpath.basename(member_path)
    rels = posixpath.join(base_dir, "_rels", f"{fname}.rels") if base_dir else f"_rels/{fname}.rels"
    return rels, base_dir


def _image_data_uri(zf: zipfile.ZipFile, path: str, img_count: list[int]) -> str | None:
    if img_count[0] >= MAX_IMAGES or path not in zf.namelist():
        return None
    try:
        raw = _read_zip_member(zf, path, MAX_IMG_BYTES)
    except ValueError:
        return None
    mime, _ = mimetypes.guess_type(path)
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    img_count[0] += 1
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _hex_color(val: str | None) -> str | None:
    if not val:
        return None
    cleaned = val.strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", cleaned):
        return f"#{cleaned.upper()}"
    return None


def _solid_fill_color(node: ET.Element | None) -> str | None:
    if node is None:
        return None
    srgb = node.find(".//a:solidFill/a:srgbClr", _NS)
    if srgb is not None:
        return _hex_color(srgb.attrib.get("val"))
    return None


def _xfrm_percent(xfrm: ET.Element | None, slide_w_emu: float, slide_h_emu: float) -> tuple[float, float, float, float]:
    if xfrm is None or slide_w_emu <= 0 or slide_h_emu <= 0:
        return (0.0, 0.0, 0.0, 0.0)
    off = xfrm.find("a:off", _NS)
    ext = xfrm.find("a:ext", _NS)
    x = float(off.attrib.get("x", 0)) if off is not None else 0.0
    y = float(off.attrib.get("y", 0)) if off is not None else 0.0
    w = float(ext.attrib.get("cx", 0)) if ext is not None else 0.0
    h = float(ext.attrib.get("cy", 0)) if ext is not None else 0.0
    return (
        round(x / slide_w_emu * 100.0, 3),
        round(y / slide_h_emu * 100.0, 3),
        round(w / slide_w_emu * 100.0, 3),
        round(h / slide_h_emu * 100.0, 3),
    )


def _extract_paragraphs(tx_body: ET.Element | None) -> list[dict[str, Any]]:
    if tx_body is None:
        return []
    paragraphs: list[dict[str, Any]] = []
    for p in tx_body.findall("a:p", _NS):
        ppr = p.find("a:pPr", _NS)
        align = ppr.attrib.get("algn", "l") if ppr is not None else "l"
        bullet = ""
        if ppr is not None:
            bu_char = ppr.find("a:buChar", _NS)
            if bu_char is not None:
                bullet = bu_char.attrib.get("char", "•")
            elif ppr.find("a:buAutoNum", _NS) is not None:
                bullet = "•"
        runs: list[dict[str, Any]] = []
        for child in p:
            tag = _local(child.tag)
            if tag in ("r", "fld"):
                t_el = child.find("a:t", _NS)
                text = t_el.text if t_el is not None and t_el.text else ""
                if not text:
                    continue
                rpr = child.find("a:rPr", _NS)
                sz = None
                bold = False
                italic = False
                color = None
                if rpr is not None:
                    if "sz" in rpr.attrib:
                        try:
                            sz = round(int(rpr.attrib["sz"]) / 100.0, 1)
                        except ValueError:
                            sz = None
                    bold = rpr.attrib.get("b") in ("1", "true")
                    italic = rpr.attrib.get("i") in ("1", "true")
                    color = _solid_fill_color(rpr)
                runs.append({
                    "text": text,
                    "size_pt": sz,
                    "bold": bold,
                    "italic": italic,
                    "color": color,
                })
            elif tag == "br":
                runs.append({"text": "\n", "size_pt": None, "bold": False, "italic": False, "color": None})
        if runs or bullet:
            paragraphs.append({"align": align, "bullet": bullet, "runs": runs})
    return paragraphs


def _collect_pptx_elements(
    container: ET.Element,
    zf: zipfile.ZipFile,
    rels: dict[str, str],
    slide_w_emu: float,
    slide_h_emu: float,
    img_count: list[int],
) -> list[dict[str, Any]]:
    elements: list[dict[str, Any]] = []
    for child in container:
        tag = _local(child.tag)
        if tag in ("sp", "cxnSp"):
            sp_pr = child.find("p:spPr", _NS)
            xfrm = sp_pr.find("a:xfrm", _NS) if sp_pr is not None else None
            x, y, w, h = _xfrm_percent(xfrm, slide_w_emu, slide_h_emu)
            prst = sp_pr.find("a:prstGeom", _NS) if sp_pr is not None else None
            prst_name = prst.attrib.get("prst", "") if prst is not None else ""
            ln = sp_pr.find("a:ln", _NS) if sp_pr is not None else None
            stroke = _solid_fill_color(ln)
            width_pt = 1.0
            if ln is not None and "w" in ln.attrib:
                try:
                    width_pt = max(0.5, round(int(ln.attrib["w"]) / EMU_PER_PT, 2))
                except ValueError:
                    width_pt = 1.0

            if tag == "cxnSp" or prst_name == "line":
                elements.append({
                    "type": "line",
                    "x": x,
                    "y": y,
                    "w": w,
                    "h": h,
                    "color": stroke or "#94A3B8",
                    "width_pt": width_pt,
                })
                continue

            fill = None
            if sp_pr is not None:
                direct_fill = sp_pr.find("a:solidFill/a:srgbClr", _NS)
                if direct_fill is not None:
                    fill = _hex_color(direct_fill.attrib.get("val"))
            paragraphs = _extract_paragraphs(child.find("p:txBody", _NS))
            if paragraphs or fill or stroke:
                elements.append({
                    "type": "shape",
                    "x": x,
                    "y": y,
                    "w": w,
                    "h": h,
                    "fill": fill,
                    "stroke": stroke,
                    "paragraphs": paragraphs,
                })
        elif tag == "pic":
            sp_pr = child.find("p:spPr", _NS)
            xfrm = sp_pr.find("a:xfrm", _NS) if sp_pr is not None else None
            x, y, w, h = _xfrm_percent(xfrm, slide_w_emu, slide_h_emu)
            blip = child.find(".//p:blipFill/a:blip", _NS) or child.find(".//a:blip", _NS)
            rid = blip.attrib.get(f"{{{_NS['r']}}}embed", "") if blip is not None else ""
            target = rels.get(rid, "")
            src = _image_data_uri(zf, target, img_count) if target else None
            if src:
                elements.append({"type": "image", "x": x, "y": y, "w": w, "h": h, "src": src})
        elif tag == "graphicFrame":
            xfrm = child.find("p:xfrm", _NS)
            x, y, w, h = _xfrm_percent(xfrm, slide_w_emu, slide_h_emu)
            tbl = child.find(".//a:tbl", _NS)
            if tbl is not None:
                rows: list[list[str]] = []
                for tr in tbl.findall("a:tr", _NS):
                    row_cells: list[str] = []
                    for tc in tr.findall("a:tc", _NS):
                        cell_parts = [t.text for t in tc.findall(".//a:t", _NS) if t.text]
                        row_cells.append("".join(cell_parts).strip())
                    if row_cells:
                        rows.append(row_cells)
                if rows:
                    elements.append({"type": "table", "x": x, "y": y, "w": w, "h": h, "rows": rows})
        elif tag == "grpSp":
            elements.extend(_collect_pptx_elements(child, zf, rels, slide_w_emu, slide_h_emu, img_count))
    return elements


def _parse_pptx(raw: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        xml_budget = [MAX_TOTAL_XML_BYTES]
        pres = _parse_xml(zf, "ppt/presentation.xml", xml_budget=xml_budget)
        if pres is None:
            return {"ok": False, "error": "ppt/presentation.xml not found"}

        sld_sz = pres.find("p:sldSz", _NS)
        slide_w_emu = float(sld_sz.attrib.get("cx", 12192000)) if sld_sz is not None else 12192000.0
        slide_h_emu = float(sld_sz.attrib.get("cy", 6858000)) if sld_sz is not None else 6858000.0

        pres_rels = _parse_rels(zf, "ppt/_rels/presentation.xml.rels", "ppt", xml_budget=xml_budget)
        slide_paths: list[str] = []
        sld_id_lst = pres.find("p:sldIdLst", _NS)
        if sld_id_lst is not None:
            for sld_id in sld_id_lst.findall("p:sldId", _NS):
                rid = sld_id.attrib.get(f"{{{_NS['r']}}}id", "")
                if rid in pres_rels:
                    slide_paths.append(pres_rels[rid])

        if not slide_paths:
            candidates = [n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
            candidates.sort(key=lambda p: int(re.search(r"(\d+)\.xml$", p).group(1)))
            slide_paths = candidates

        img_count = [0]
        slides: list[dict[str, Any]] = []
        for idx, spath in enumerate(slide_paths[:MAX_SLIDES], start=1):
            sroot = _parse_xml(zf, spath, xml_budget=xml_budget)
            if sroot is None:
                continue
            rels_path, base_dir = _rels_path_for(spath)
            srels = _parse_rels(zf, rels_path, base_dir, xml_budget=xml_budget)

            bg = None
            bg_srgb = sroot.find("p:cSld/p:bg/p:bgPr/a:solidFill/a:srgbClr", _NS)
            if bg_srgb is not None:
                bg = _hex_color(bg_srgb.attrib.get("val"))
            if not bg:
                bg = "#FFFFFF"

            notes = ""
            for target in srels.values():
                if "notesSlide" in target and target.endswith(".xml"):
                    nroot = _parse_xml(zf, target, xml_budget=xml_budget)
                    if nroot is not None:
                        parts = [t.text for t in nroot.findall(".//a:t", _NS) if t.text]
                        notes = " ".join(parts).strip()
                    break

            sp_tree = sroot.find("p:cSld/p:spTree", _NS)
            elements = (
                _collect_pptx_elements(sp_tree, zf, srels, slide_w_emu, slide_h_emu, img_count)
                if sp_tree is not None
                else []
            )
            slides.append({
                "index": idx,
                "bg": bg,
                "notes": notes,
                "elements": elements,
            })

        return {
            "ok": True,
            "kind": "pptx",
            "slide_w_pt": round(slide_w_emu / EMU_PER_PT, 2),
            "slide_h_pt": round(slide_h_emu / EMU_PER_PT, 2),
            "slides": slides,
        }


def _parse_docx(raw: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        xml_budget = [MAX_TOTAL_XML_BYTES]
        doc = _parse_xml(zf, "word/document.xml", xml_budget=xml_budget)
        if doc is None:
            return {"ok": False, "error": "word/document.xml not found"}
        rels = _parse_rels(zf, "word/_rels/document.xml.rels", "word", xml_budget=xml_budget)
        body = doc.find("w:body", _NS)
        if body is None:
            return {"ok": True, "kind": "docx", "blocks": []}

        img_count = [0]
        blocks: list[dict[str, Any]] = []
        for child in body:
            tag = _local(child.tag)
            if tag == "p":
                ppr = child.find("w:pPr", _NS)
                style_val = ""
                is_list = False
                if ppr is not None:
                    pstyle = ppr.find("w:pStyle", _NS)
                    if pstyle is not None:
                        style_val = pstyle.attrib.get(f"{{{_NS['w']}}}val", "")
                    is_list = ppr.find("w:numPr", _NS) is not None

                runs: list[dict[str, Any]] = []
                for r in child.findall(".//w:r", _NS):
                    for blip in r.findall(".//a:blip", _NS):
                        rid = blip.attrib.get(f"{{{_NS['r']}}}embed", "")
                        src = _image_data_uri(zf, rels.get(rid, ""), img_count)
                        if src:
                            blocks.append({"type": "image", "src": src})
                    t_parts = [t.text for t in r.findall("w:t", _NS) if t.text]
                    if r.find("w:br", _NS) is not None:
                        t_parts.append("\n")
                    text = "".join(t_parts)
                    if not text:
                        continue
                    rpr = r.find("w:rPr", _NS)
                    bold = rpr is not None and rpr.find("w:b", _NS) is not None
                    italic = rpr is not None and rpr.find("w:i", _NS) is not None
                    color = None
                    if rpr is not None:
                        c_el = rpr.find("w:color", _NS)
                        if c_el is not None:
                            color = _hex_color(c_el.attrib.get(f"{{{_NS['w']}}}val"))
                    runs.append({"text": text, "bold": bold, "italic": italic, "color": color})

                if not runs:
                    continue
                heading_match = re.match(r"^(?:Heading|Заголовок)(\d)$", style_val, re.IGNORECASE)
                if heading_match:
                    blocks.append({"type": "heading", "level": int(heading_match.group(1)), "runs": runs})
                elif style_val.lower() == "title":
                    blocks.append({"type": "heading", "level": 1, "runs": runs})
                elif style_val.lower() == "subtitle":
                    blocks.append({"type": "heading", "level": 2, "runs": runs})
                else:
                    blocks.append({"type": "paragraph", "list": is_list, "runs": runs})
            elif tag == "tbl":
                rows: list[list[str]] = []
                for tr in child.findall("w:tr", _NS):
                    row_cells: list[str] = []
                    for tc in tr.findall("w:tc", _NS):
                        paras: list[str] = []
                        for p in tc.findall("w:p", _NS):
                            txt = "".join(t.text for t in p.findall(".//w:t", _NS) if t.text).strip()
                            if txt:
                                paras.append(txt)
                        row_cells.append("\n".join(paras))
                    if row_cells:
                        rows.append(row_cells)
                if rows:
                    blocks.append({"type": "table", "rows": rows})

        return {"ok": True, "kind": "docx", "blocks": blocks}


def _col_ref_to_idx(ref: str):
    m = re.match(r"^\s*([A-Za-z]{1,4})", ref)
    if not m:
        return None
    letters = m.group(1).upper()
    if len(letters) > 3:
        return MAX_SPREADSHEET_COLS
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _parse_xlsx(raw: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        xml_budget = [MAX_TOTAL_XML_BYTES]
        shared_strings: list[str] = []
        sst = _parse_xml(zf, "xl/sharedStrings.xml", xml_budget=xml_budget)
        if sst is not None:
            for si in sst.findall("s:si", _NS):
                parts = [t.text for t in si.findall(".//s:t", _NS) if t.text]
                shared_strings.append("".join(parts))

        wb = _parse_xml(zf, "xl/workbook.xml", xml_budget=xml_budget)
        wb_rels = _parse_rels(zf, "xl/_rels/workbook.xml.rels", "xl", xml_budget=xml_budget)
        sheet_entries: list[tuple[str, str]] = []
        if wb is not None:
            for sh in wb.findall(".//s:sheet", _NS):
                name = sh.attrib.get("name", "Sheet")
                rid = sh.attrib.get(f"{{{_NS['r']}}}id", "")
                if rid in wb_rels:
                    sheet_entries.append((name, wb_rels[rid]))

        if not sheet_entries:
            candidates = sorted(n for n in zf.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
            sheet_entries = [(f"Sheet {i}", path) for i, path in enumerate(candidates, start=1)]

        sheets: list[dict[str, Any]] = []
        for name, path in sheet_entries[:MAX_SHEETS]:
            sroot = _parse_xml(zf, path, xml_budget=xml_budget)
            if sroot is None:
                continue
            rows: list[list[str]] = []
            total_rows = 0
            truncated = False
            sheet_data = sroot.find("s:sheetData", _NS)
            if sheet_data is not None:
                all_rows = sheet_data.findall("s:row", _NS)
                total_rows = len(all_rows)
                if total_rows > MAX_SPREADSHEET_ROWS:
                    truncated = True
                    all_rows = all_rows[:MAX_SPREADSHEET_ROWS]
                for r_el in all_rows:
                    row_vals: list[str] = []
                    for c_el in r_el.findall("s:c", _NS):
                        ref = c_el.attrib.get("r", "")
                        parsed_idx = _col_ref_to_idx(ref) if ref else None
                        col_idx = len(row_vals) if parsed_idx is None else parsed_idx
                        if col_idx >= MAX_SPREADSHEET_COLS:
                            truncated = True
                            continue
                        while len(row_vals) <= col_idx:
                            row_vals.append("")
                        ctype = c_el.attrib.get("t", "")
                        val = ""
                        if ctype == "s":
                            v_el = c_el.find("s:v", _NS)
                            if v_el is not None and v_el.text:
                                try:
                                    val = shared_strings[int(v_el.text)]
                                except (ValueError, IndexError):
                                    val = v_el.text
                        elif ctype == "inlineStr":
                            val = "".join(t.text for t in c_el.findall(".//s:t", _NS) if t.text)
                        elif ctype == "b":
                            v_el = c_el.find("s:v", _NS)
                            val = "TRUE" if (v_el is not None and v_el.text == "1") else "FALSE"
                        else:
                            v_el = c_el.find("s:v", _NS)
                            val = v_el.text if v_el is not None and v_el.text is not None else ""
                        row_vals[col_idx] = val
                    rows.append(row_vals)
            sheets.append({"name": name, "rows": rows, "total_rows": total_rows, "truncated": truncated})

        return {"ok": True, "kind": "spreadsheet", "sheets": sheets}


def _parse_delimited(raw: bytes, filename: str) -> dict[str, Any]:
    text: str | None = None
    for enc in ("utf-8-sig", "utf-8", "cp1251", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return {"ok": False, "error": "unable to decode delimited text"}

    ext = Path(filename.replace("\\", "/")).suffix.lower()
    delim = "\t" if ext == ".tsv" else ","
    if ext != ".tsv":
        sample = text[:4096]
        if sample.count(";") > sample.count(",") and sample.count(";") > 0:
            delim = ";"

    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows: list[list[str]] = []
    total_rows = 0
    truncated = False
    for row in reader:
        total_rows += 1
        if len(rows) < MAX_SPREADSHEET_ROWS:
            rows.append(row[:MAX_SPREADSHEET_COLS])
            if len(row) > MAX_SPREADSHEET_COLS:
                truncated = True
        else:
            truncated = True
    sheet_name = Path(filename.replace("\\", "/")).name or "Data"
    return {
        "ok": True,
        "kind": "spreadsheet",
        "sheets": [{"name": sheet_name, "rows": rows, "total_rows": total_rows, "truncated": truncated}],
    }


def _parse_zip(raw: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        infos = zf.infolist()
        entries = [
            {
                "path": info.filename,
                "size": info.file_size,
                "compressed": info.compress_size,
                "is_dir": info.is_dir(),
            }
            for info in infos[:MAX_ARCHIVE_ENTRIES]
        ]
        return {"ok": True, "kind": "archive", "entries": entries, "total": len(infos)}


def parse_preview(raw: bytes, filename: str) -> dict[str, Any]:
    """Parse Office/tabular/archive bytes into a structured JSON preview payload."""
    ext = Path(filename.replace("\\", "/")).suffix.lower()
    try:
        if ext == ".pptx":
            return _parse_pptx(raw)
        if ext == ".docx":
            return _parse_docx(raw)
        if ext == ".xlsx":
            return _parse_xlsx(raw)
        if ext in (".csv", ".tsv"):
            return _parse_delimited(raw, filename)
        if ext == ".zip":
            return _parse_zip(raw)
        return {"ok": False, "error": f"unsupported preview format: {ext or 'unknown'}"}
    except zipfile.BadZipFile:
        return {"ok": False, "error": "invalid or corrupted archive"}
    except ET.ParseError as exc:
        return {"ok": False, "error": f"xml parse error: {exc}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
