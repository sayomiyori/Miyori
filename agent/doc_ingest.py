"""Phase 8 Document Intelligence & OCR ingestion into Context Vault.

Produces canonical ``--- Page N ---`` markers consumed by ``agent/ctx_index.py``
so PDFs, Office files, and scanned documents are searchable with page-accurate
``<label>:p.<page>:L<start>-L<end>`` citations without flooding the 512K window.
"""

from __future__ import annotations

import base64
import io
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Callable

IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})
OFFICE_EXTS = frozenset({".docx", ".pptx", ".xlsx"})
TEXT_EXTS = frozenset({
    ".txt", ".md", ".markdown", ".rst", ".log", ".ini", ".toml",
    ".yaml", ".yml", ".json", ".xml", ".csv", ".tsv", ".html", ".htm",
})
SUPPORTED_DOC_EXTS = frozenset({".pdf"}) | OFFICE_EXTS | IMAGE_EXTS | TEXT_EXTS

_DOCX_NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
}
_PAGE_MARKER_RE = re.compile(r"^\s*(?:---|===)\s*Page\s+(\d+)\s*(?:---|===)\s*$", re.IGNORECASE)


def is_rich_document(path: Path) -> bool:
    """Return True for binary/layout formats that need structured parsing or OCR."""
    return path.suffix.lower() in (frozenset({".pdf"}) | OFFICE_EXTS | IMAGE_EXTS)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)) or str(default))
    except ValueError:
        return default


def _sniff_image_mime(blob: bytes) -> str:
    if blob.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if blob.startswith(b"\x89PNG"):
        return "image/png"
    if len(blob) >= 12 and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


from .security import is_local_url as _is_local_url


def _normalize_ocr_response(data: Any) -> str:
    if isinstance(data, str):
        return data.strip()
    if isinstance(data, dict):
        for key in ("markdown", "text", "content"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        lines = data.get("lines")
        if isinstance(lines, list):
            parts = [str(item.get("text") if isinstance(item, dict) else item).strip() for item in lines]
            return "\n".join(p for p in parts if p)
    return ""


def _call_external_parser(
    path: Path,
    *,
    page_start: int = 1,
    page_end: int = 0,
    ocr: str = "auto",
) -> dict[str, Any] | None:
    """Call optional MinerU / Docling HTTP parser configured via MIYORI_DOC_PARSER_URL."""
    url = (os.environ.get("MIYORI_DOC_PARSER_URL") or "").strip()
    if not url:
        return None
    import httpx

    raw = path.read_bytes()
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    timeout = float(_env_int("MIYORI_DOC_PARSER_TIMEOUT", 180))
    headers: dict[str, str] = {}
    key = (os.environ.get("MIYORI_DOC_PARSER_KEY") or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = {"ocr": ocr, "page_start": str(page_start), "page_end": str(page_end)}
    with httpx.Client(timeout=timeout, trust_env=not _is_local_url(url)) as client:
        resp = client.post(
            url,
            files={"file": (path.name, raw, mime)},
            data=data,
            headers=headers,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"MIYORI_DOC_PARSER_URL HTTP {resp.status_code}: {resp.text[:300]}")
        payload = resp.json()

    pages: list[tuple[int, str]] = []
    if isinstance(payload, dict) and isinstance(payload.get("pages"), list):
        for idx, item in enumerate(payload["pages"], start=1):
            if isinstance(item, dict):
                pno = int(item.get("page") or idx)
                txt = str(item.get("markdown") or item.get("text") or item.get("content") or "").strip()
            else:
                pno = idx
                txt = str(item or "").strip()
            pages.append((pno, txt))
    elif isinstance(payload, dict):
        text = _normalize_ocr_response(payload)
        pages = _split_text_into_pages(text)
    if page_start > 1 or page_end > 0:
        pages = [
            (p, t)
            for p, t in pages
            if p >= page_start and (page_end <= 0 or p <= page_end)
        ]
    backend = str(payload.get("backend") or "external-parser") if isinstance(payload, dict) else "external-parser"
    return {
        "pages": pages,
        "backend": backend,
        "pages_ocr": int(payload.get("pages_ocr") or 0) if isinstance(payload, dict) else 0,
    }


def _ocr_via_http(image_bytes: bytes, mime: str, *, page_num: int) -> str | None:
    url = (os.environ.get("MIYORI_OCR_URL") or "").strip()
    if not url:
        return None
    import httpx

    timeout = float(_env_int("MIYORI_OCR_TIMEOUT", 120))
    headers: dict[str, str] = {}
    key = (os.environ.get("MIYORI_OCR_KEY") or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    ext = mimetypes.guess_extension(mime) or ".png"
    with httpx.Client(timeout=timeout, trust_env=not _is_local_url(url)) as client:
        resp = client.post(
            url,
            files={"file": (f"page_{page_num}{ext}", image_bytes, mime)},
            data={"page": str(page_num)},
            headers=headers,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"MIYORI_OCR_URL HTTP {resp.status_code}: {resp.text[:300]}")
        return _normalize_ocr_response(resp.json())


def _resolve_vision_ocr_target() -> tuple[str, str, str] | None:
    base = (
        os.environ.get("MIYORI_OCR_VISION_BASE")
        or os.environ.get("MIYORI_MODEL_BASE")
        or ""
    ).strip().rstrip("/")
    if base:
        model = (
            os.environ.get("MIYORI_OCR_VISION_MODEL")
            or os.environ.get("MIYORI_MODEL_NAME")
            or os.environ.get("MIYORI_MODEL")
            or "qwen4-35b-a3b"
        ).strip()
        key = (
            os.environ.get("MIYORI_OCR_VISION_KEY")
            or os.environ.get("MIYORI_MODEL_KEY")
            or ""
        ).strip()
        return base, model, key
    try:
        from . import core as _core

        reg = getattr(_core, "model_registry", None)
        if reg is not None:
            def_model = _core.default_model()
            if def_model and reg.online(def_model):
                c_base, c_model, c_tok, _proto, _ctx = _core.endpoint_info(def_model)
                if c_base:
                    eff_m = (os.environ.get("MIYORI_OCR_VISION_MODEL") or c_model).strip()
                    return c_base.rstrip("/"), eff_m, c_tok
    except Exception:
        pass
    return None


def _ocr_via_vision(image_bytes: bytes, mime: str, *, page_num: int) -> str | None:
    resolved = _resolve_vision_ocr_target()
    if resolved is None:
        return None
    base, model, key = resolved
    import httpx

    endpoint = base if base.endswith("/chat/completions") else (
        f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"
    )
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    b64 = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": model,
        "stream": False,
        "temperature": 0.0,
        "max_tokens": _env_int("MIYORI_OCR_MAX_TOKENS", 2048),
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"Transcribe page {page_num} faithfully as clean Markdown. "
                        "Preserve headings, lists, numbers, and Markdown tables. "
                        "Output only the transcribed document text."
                    ),
                },
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64}"},
                },
            ],
        }],
    }
    timeout = float(_env_int("MIYORI_OCR_TIMEOUT", 120))
    with httpx.Client(timeout=timeout, trust_env=not _is_local_url(endpoint)) as client:
        resp = client.post(endpoint, json=payload, headers=headers)
        if resp.status_code >= 400:
            raise RuntimeError(f"vision OCR HTTP {resp.status_code}: {resp.text[:300]}")
        body = resp.json()
    msg = ((body.get("choices") or [{}])[0].get("message") or {})
    return str(msg.get("content") or "").strip()


def _ocr_via_local(image_bytes: bytes) -> tuple[str, str] | None:
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        engine = RapidOCR()
        result, _ = engine(image_bytes)
        if result:
            lines = [str(item[1]).strip() for item in result if len(item) >= 2 and str(item[1]).strip()]
            return ("\n".join(lines), "rapidocr")
        return ("", "rapidocr")
    except Exception:
        pass

    tess = shutil.which("tesseract")
    if tess:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tf.write(image_bytes)
            tmp_path = Path(tf.name)
        try:
            proc = subprocess.run(
                [tess, str(tmp_path), "stdout", "--psm", "6"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode == 0:
                return ((proc.stdout or "").strip(), "tesseract")
        finally:
            tmp_path.unlink(missing_ok=True)
    return None


def _ocr_image_bytes(image_bytes: bytes, mime: str, *, page_num: int = 1) -> tuple[str, str]:
    """Run OCR via PaddleOCR HTTP, Vision model, or local OCR binary."""
    errors: list[str] = []
    if (os.environ.get("MIYORI_OCR_URL") or "").strip():
        try:
            txt = _ocr_via_http(image_bytes, mime, page_num=page_num)
            if txt is not None:
                return (txt, "paddleocr-http")
        except Exception as exc:
            errors.append(str(exc))

    if _resolve_vision_ocr_target() is not None:
        try:
            txt = _ocr_via_vision(image_bytes, mime, page_num=page_num)
            if txt is not None:
                return (txt, "vision-ocr")
        except Exception as exc:
            errors.append(str(exc))

    local = _ocr_via_local(image_bytes)
    if local is not None:
        return local

    detail = "; ".join(errors) if errors else "configure MIYORI_OCR_URL or MIYORI_OCR_VISION_BASE"
    return (f"[OCR unavailable on page {page_num}: {detail}]", "none")


def _split_text_into_pages(text: str) -> list[tuple[int, str]]:
    if not text:
        return [(1, "")]
    if "\f" in text:
        parts = text.split("\f")
        return [(idx, part.strip()) for idx, part in enumerate(parts, start=1)]
    lines = text.splitlines(keepends=True)
    pages: list[tuple[int, str]] = []
    cur_page = 1
    buf: list[str] = []
    saw_marker = False
    for line in lines:
        m = _PAGE_MARKER_RE.match(line.strip())
        if m:
            if saw_marker or "".join(buf).strip():
                pages.append((cur_page, "".join(buf).strip()))
            cur_page = int(m.group(1))
            buf = []
            saw_marker = True
            continue
        buf.append(line)
    if saw_marker or buf:
        pages.append((cur_page, "".join(buf).strip()))
    return pages or [(1, text.strip())]


_MAX_PDF_EMBED_IMAGE_BYTES = 16 * 1024 * 1024


def _pdf_max_pages() -> int:
    return max(1, min(_env_int("MIYORI_DOC_MAX_PAGES", 300), 1000))


def _pdf_max_ocr_pages() -> int:
    return max(1, min(_env_int("MIYORI_DOC_MAX_OCR_PAGES", 300), 500))


def _pdf_max_pixels() -> int:
    return max(1_000_000, _env_int("MIYORI_DOC_MAX_PIXELS", 16_000_000))


def _clamped_render_scale(width_pt: float, height_pt: float, *, default_scale: float = 2.0) -> float:
    w = max(1.0, float(width_pt or 612.0))
    h = max(1.0, float(height_pt or 792.0))
    max_px = float(_pdf_max_pixels())
    max_scale = (max_px / (w * h)) ** 0.5
    return max(1e-3, min(default_scale, max_scale))


def _extract_pdf_pages(
    path: Path,
    *,
    page_start: int = 1,
    page_end: int = 0,
) -> tuple[list[tuple[int, str, bytes | None]], str]:
    """Extract per-page text and optional embedded image bytes for PDFs (bounded pages)."""
    start = max(1, int(page_start or 1))
    end = int(page_end or 0)
    max_pages = _pdf_max_pages()

    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(path))
        total = len(reader.pages)
        req_last = min(total, end) if end > 0 else total
        last = min(req_last, start + max_pages - 1)
        out: list[tuple[int, str, bytes | None]] = []
        for pno in range(start, last + 1):
            page = reader.pages[pno - 1]
            txt = (page.extract_text() or "").strip()
            img_blob: bytes | None = None
            try:
                imgs = list(getattr(page, "images", []) or [])
                if imgs:
                    blob = bytes(imgs[0].data)
                    if len(blob) <= _MAX_PDF_EMBED_IMAGE_BYTES:
                        img_blob = blob
            except Exception:
                img_blob = None
            out.append((pno, txt, img_blob))
        if req_last > last and out:
            pno_last, txt_last, blob_last = out[-1]
            notice = f"[PDF page limit reached ({max_pages} pages, showing {start}-{last} of {total}); pass page_start/page_end to read more]"
            out[-1] = (pno_last, f"{txt_last}\n\n{notice}".strip(), blob_last)
        return (out, "pypdf")
    except ImportError:
        pass

    try:
        import fitz  # type: ignore

        doc = fitz.open(str(path))
        try:
            total = len(doc)
            req_last = min(total, end) if end > 0 else total
            last = min(req_last, start + max_pages - 1)
            out = []
            for pno in range(start, last + 1):
                page = doc[pno - 1]
                txt = (page.get_text("text") or "").strip()
                # Render pixmaps lazily in _render_pdf_page_png only when OCR is actually needed.
                out.append((pno, txt, None))
            if req_last > last and out:
                pno_last, txt_last, blob_last = out[-1]
                notice = f"[PDF page limit reached ({max_pages} pages, showing {start}-{last} of {total}); pass page_start/page_end to read more]"
                out[-1] = (pno_last, f"{txt_last}\n\n{notice}".strip(), blob_last)
            return (out, "pymupdf")
        finally:
            doc.close()
    except ImportError:
        pass

    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        eff_end = min(end, start + max_pages - 1) if end > 0 else (start + max_pages - 1)
        cmd = [pdftotext, "-f", str(start), "-l", str(eff_end), str(path), "-"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"pdftotext failed: {proc.stderr[:300]}")
        raw_pages = (proc.stdout or "").split("\f")
        if raw_pages and not raw_pages[-1].strip():
            raw_pages.pop()
        out = [(start + i, txt.strip(), None) for i, txt in enumerate(raw_pages[:max_pages])]
        return (out or [(start, "", None)], "pdftotext")

    raise RuntimeError(
        "no PDF reader installed (install pypdf, pymupdf, or poppler pdftotext, "
        "or set MIYORI_DOC_PARSER_URL)"
    )


def _render_pdf_page_png(path: Path, page_num: int) -> bytes | None:
    try:
        import pypdfium2 as pdfium  # type: ignore

        pdf = pdfium.PdfDocument(str(path))
        try:
            page = pdf[page_num - 1]
            w_pt, h_pt = page.get_size()
            scale = _clamped_render_scale(w_pt, h_pt, default_scale=2.0)
            pil_img = page.render(scale=scale).to_pil()
            buf = io.BytesIO()
            pil_img.save(buf, format="PNG")
            return buf.getvalue()
        finally:
            pdf.close()
    except Exception:
        pass

    try:
        import fitz  # type: ignore

        doc = fitz.open(str(path))
        try:
            page = doc[page_num - 1]
            rect = page.rect
            scale = _clamped_render_scale(rect.width, rect.height, default_scale=150.0 / 72.0)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
            return pix.tobytes("png")
        finally:
            doc.close()
    except Exception:
        pass

    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = str(Path(tmp) / "p")
            proc = subprocess.run(
                [pdftoppm, "-png", "-r", "150", "-f", str(page_num), "-l", str(page_num), str(path), prefix],
                capture_output=True,
                timeout=60,
            )
            if proc.returncode == 0:
                pngs = sorted(Path(tmp).glob("p*.png"))
                if pngs:
                    return pngs[0].read_bytes()
    return None


def _table_to_markdown(rows: list[list[Any]]) -> str:
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    norm = [[str(c).replace("\n", " ").replace("|", "\\|").strip() for c in r] + [""] * (width - len(r)) for r in rows]
    header = "| " + " | ".join(norm[0]) + " |"
    sep = "| " + " | ".join(["---"] * width) + " |"
    body = ["| " + " | ".join(r) + " |" for r in norm[1:]]
    return "\n".join([header, sep, *body])


def _extract_docx_pages(raw: bytes) -> list[tuple[int, str]]:
    from . import office_preview

    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        xml_bytes = office_preview._read_zip_member(zf, "word/document.xml")
    root = office_preview.parse_xml_bytes(xml_bytes, name="word/document.xml")
    body = root.find("w:body", _DOCX_NS)
    if body is None:
        return [(1, "")]

    pages: list[list[str]] = [[]]
    for child in body:
        tag = child.tag.split("}", 1)[-1]
        if tag == "p":
            ppr = child.find("w:pPr", _DOCX_NS)
            style_val = ""
            is_list = False
            if ppr is not None:
                pstyle = ppr.find("w:pStyle", _DOCX_NS)
                if pstyle is not None:
                    style_val = pstyle.attrib.get(f"{{{_DOCX_NS['w']}}}val", "")
                is_list = ppr.find("w:numPr", _DOCX_NS) is not None
                if ppr.find("w:pageBreakBefore", _DOCX_NS) is not None and pages[-1]:
                    pages.append([])

            para_buf: list[str] = []
            for elem in child.iter():
                etag = elem.tag.split("}", 1)[-1]
                if etag == "t" and elem.text:
                    para_buf.append(elem.text)
                elif etag == "lastRenderedPageBreak":
                    txt_so_far = "".join(para_buf).strip()
                    if txt_so_far:
                        pages[-1].append(txt_so_far)
                        para_buf = []
                    if pages[-1]:
                        pages.append([])
                elif etag == "br":
                    br_type = elem.attrib.get(f"{{{_DOCX_NS['w']}}}type", "")
                    if br_type == "page":
                        txt_so_far = "".join(para_buf).strip()
                        if txt_so_far:
                            pages[-1].append(txt_so_far)
                            para_buf = []
                        if pages[-1]:
                            pages.append([])
                    else:
                        para_buf.append("\n")

            text = "".join(para_buf).strip()
            if text:
                hm = re.match(r"^(?:Heading|Заголовок)(\d)$", style_val, re.IGNORECASE)
                if hm:
                    text = f"{'#' * min(6, int(hm.group(1)))} {text}"
                elif style_val.lower() == "title":
                    text = f"# {text}"
                elif is_list:
                    text = f"- {text}"
                pages[-1].append(text)
        elif tag == "tbl":
            rows: list[list[str]] = []
            for tr in child.findall("w:tr", _DOCX_NS):
                cells: list[str] = []
                for tc in tr.findall("w:tc", _DOCX_NS):
                    cell_txt = " ".join(
                        "".join(t.text for t in p.findall(".//w:t", _DOCX_NS) if t.text).strip()
                        for p in tc.findall("w:p", _DOCX_NS)
                    ).strip()
                    cells.append(cell_txt)
                if any(cells):
                    rows.append(cells)
            md_tbl = _table_to_markdown(rows)
            if md_tbl:
                pages[-1].append(md_tbl)

    return [(idx, "\n\n".join(blocks).strip()) for idx, blocks in enumerate(pages, start=1) if blocks] or [(1, "")]


def _extract_office_pages(path: Path) -> tuple[list[tuple[int, str]], str]:
    from . import office_preview

    raw = path.read_bytes()
    ext = path.suffix.lower()
    if ext == ".docx":
        return (_extract_docx_pages(raw), "docx-xml")

    parsed = office_preview.parse_preview(raw, path.name)
    if not parsed.get("ok"):
        raise RuntimeError(str(parsed.get("error") or f"failed to parse {path.name}"))

    if ext == ".pptx":
        pages: list[tuple[int, str]] = []
        for idx, slide in enumerate(parsed.get("slides") or [], start=1):
            lines = [f"## Slide {idx}"]
            for el in slide.get("elements") or []:
                if el.get("paragraphs"):
                    for p in el.get("paragraphs") or []:
                        txt = "".join(r.get("text", "") for r in p.get("runs") or []).strip()
                        if txt:
                            lines.append(f"- {txt}" if (p.get("list") or p.get("bullet")) else txt)
                elif el.get("type") == "table":
                    md = _table_to_markdown(el.get("rows") or [])
                    if md:
                        lines.append(md)
            pages.append((idx, "\n\n".join(lines).strip()))
        return (pages or [(1, "")], "pptx-xml")

    if ext == ".xlsx":
        pages = []
        for idx, sheet in enumerate(parsed.get("sheets") or [], start=1):
            name = sheet.get("name") or f"Sheet {idx}"
            md = _table_to_markdown(sheet.get("rows") or [])
            body = f"## Sheet: {name}\n\n{md}" if md else f"## Sheet: {name}"
            pages.append((idx, body.strip()))
        return (pages or [(1, "")], "xlsx-xml")

    raise RuntimeError(f"unsupported office extension: {ext}")


def ingest_document(
    path: Path,
    *,
    ocr: str = "auto",
    page_start: int = 1,
    page_end: int = 0,
    ocr_fn: Callable[[bytes, str, int], tuple[str, str]] | None = None,
    parser_fn: Callable[[Path, int, int, str], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Parse a document into ``--- Page N ---`` marked text with optional OCR."""
    ocr_mode = (ocr or "auto").strip().lower()
    if ocr_mode not in {"auto", "force", "off"}:
        return {"ok": False, "error": f"invalid ocr mode {ocr!r}; expected auto | force | off"}

    target = Path(path)
    if not target.exists():
        return {"ok": False, "error": f"file not found: {target}"}
    if target.is_dir():
        return {"ok": False, "error": f"path is a directory: {target}"}
    ext = target.suffix.lower()
    if ext not in SUPPORTED_DOC_EXTS:
        return {"ok": False, "error": f"unsupported extension {ext!r}"}

    max_bytes = _env_int("MIYORI_DOC_MAX_BYTES", 104_857_600)
    size = target.stat().st_size
    if size > max_bytes:
        return {"ok": False, "error": f"file exceeds MIYORI_DOC_MAX_BYTES ({size} > {max_bytes})"}

    def _run_ocr(blob: bytes, mime: str, pno: int) -> tuple[str, str]:
        if ocr_fn is not None:
            return ocr_fn(blob, mime, pno)
        return _ocr_image_bytes(blob, mime, page_num=pno)

    if is_rich_document(target):
        ext_res = (
            parser_fn(target, page_start, page_end, ocr_mode)
            if parser_fn is not None
            else _call_external_parser(target, page_start=page_start, page_end=page_end, ocr=ocr_mode)
        )
        if ext_res is not None:
            pages = ext_res.get("pages") or [(1, "")]
            formatted = "\n\n".join(f"--- Page {p} ---\n{txt}".rstrip() for p, txt in pages)
            return {
                "ok": True,
                "path": str(target),
                "text": formatted,
                "pages_total": len(pages),
                "pages_ocr": int(ext_res.get("pages_ocr") or 0),
                "backend": str(ext_res.get("backend") or "external-parser"),
                "bytes": len(formatted.encode("utf-8")),
            }

    pages_out: list[tuple[int, str]] = []
    pages_ocr = 0
    backend = "text"

    try:
        if ext in IMAGE_EXTS:
            mime = mimetypes.guess_type(target.name)[0] or "image/png"
            if ocr_mode == "off":
                pages_out = [(1, "[OCR skipped on page 1 (ocr=off)]")]
                backend = "none"
            else:
                txt, ocr_backend = _run_ocr(target.read_bytes(), mime, 1)
                if ocr_backend == "none":
                    return {"ok": False, "error": txt or "OCR unavailable", "path": str(target)}
                pages_out = [(1, txt)]
                pages_ocr = 1
                backend = ocr_backend
        elif ext == ".pdf":
            raw_pdf_pages, pdf_backend = _extract_pdf_pages(target, page_start=page_start, page_end=page_end)
            backend = pdf_backend
            min_chars = _env_int("MIYORI_OCR_MIN_CHARS", 40)
            max_ocr_pages = _pdf_max_ocr_pages()
            ocr_failures: list[str] = []
            all_empty_before_ocr = bool(raw_pdf_pages) and all(not (t or "").strip() for _, t, _ in raw_pdf_pages)
            for pno, txt, img_blob in raw_pdf_pages:
                needs_ocr = (ocr_mode == "force") or (ocr_mode == "auto" and len(txt.strip()) < min_chars)
                if needs_ocr:
                    if pages_ocr >= max_ocr_pages:
                        limit_msg = f"[OCR page limit reached ({max_ocr_pages} pages); pass page_start/page_end to OCR remaining pages]"
                        txt = f"{txt}\n\n{limit_msg}".strip() if txt else limit_msg
                        pages_out.append((pno, txt))
                        continue
                    blob = img_blob if img_blob is not None else _render_pdf_page_png(target, pno)
                    if blob is not None:
                        ocr_txt, ocr_backend = _run_ocr(blob, _sniff_image_mime(blob), pno)
                        if ocr_backend != "none":
                            pages_ocr += 1
                            backend = f"{pdf_backend}+{ocr_backend}" if ocr_backend not in backend else backend
                            txt = f"{txt}\n\n{ocr_txt}".strip() if txt and ocr_txt else (ocr_txt or txt)
                        else:
                            ocr_failures.append(ocr_txt or f"OCR unavailable on page {pno}")
                            txt = txt or ocr_txt
                    else:
                        msg = f"[OCR skipped on page {pno}: no PDF page renderer installed]"
                        ocr_failures.append(msg)
                        if not txt:
                            txt = msg
                elif ocr_mode == "off" and not txt:
                    txt = f"[OCR skipped on page {pno} (ocr=off)]"
                pages_out.append((pno, txt))
            if ocr_mode == "force" and pages_ocr == 0:
                err_msg = ocr_failures[0] if ocr_failures else "OCR unavailable: no pages were OCR-processed"
                return {"ok": False, "error": err_msg, "path": str(target)}
            if ocr_mode == "auto" and all_empty_before_ocr and pages_ocr == 0 and ocr_failures:
                return {"ok": False, "error": ocr_failures[0], "path": str(target)}
        elif ext in OFFICE_EXTS:
            all_pages, backend = _extract_office_pages(target)
            start = max(1, int(page_start or 1))
            end = int(page_end or 0)
            pages_out = [
                (p, t)
                for p, t in all_pages
                if p >= start and (end <= 0 or p <= end)
            ] or [(start, "")]
        else:
            raw_text = target.read_text(encoding="utf-8", errors="replace")
            all_pages = _split_text_into_pages(raw_text)
            start = max(1, int(page_start or 1))
            end = int(page_end or 0)
            pages_out = [
                (p, t)
                for p, t in all_pages
                if p >= start and (end <= 0 or p <= end)
            ] or [(start, "")]
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "path": str(target)}

    formatted = "\n\n".join(f"--- Page {p} ---\n{txt}".rstrip() for p, txt in pages_out)
    return {
        "ok": True,
        "path": str(target),
        "text": formatted,
        "pages_total": len(pages_out),
        "pages_ocr": pages_ocr,
        "backend": backend,
        "bytes": len(formatted.encode("utf-8")),
    }


def ingest_and_index(
    path: Path,
    *,
    label: str = "",
    ocr: str = "auto",
    page_start: int = 1,
    page_end: int = 0,
    session_id: str = "",
    owner: str = "",
    ocr_fn: Callable[[bytes, str, int], tuple[str, str]] | None = None,
    parser_fn: Callable[[Path, int, int, str], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Ingest a document with page markers and index it into Context Vault."""
    from . import ctx_index

    target = Path(path)
    res = ingest_document(
        target,
        ocr=ocr,
        page_start=page_start,
        page_end=page_end,
        ocr_fn=ocr_fn,
        parser_fn=parser_fn,
    )
    if not res.get("ok"):
        return res

    eff_label = (label or "").strip() or target.name
    idx = ctx_index.index_text(
        res["text"],
        label=eff_label,
        session_id=session_id,
        owner=owner,
        context_bytes=160,
    )
    return {
        "ok": True,
        "label": idx["label"],
        "source_id": idx["source_id"],
        "chunks": idx["chunks"],
        "bytes": idx.get("raw_bytes", res["bytes"]),
        "pages_total": res["pages_total"],
        "pages_ocr": res["pages_ocr"],
        "backend": res["backend"],
        "sample_citation": f"{idx['label']}:p.1:L1",
    }
