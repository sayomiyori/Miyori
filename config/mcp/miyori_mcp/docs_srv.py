"""Document server: read, write, convert, list.

The model should never have to ask a human to unzip a docx. Everything goes through
MarkItDown on the way in, and out as markdown unless the user asked for a specific format.
"""

from __future__ import annotations

import base64
import html
import mimetypes
from pathlib import Path
import re
import zipfile

import httpx
from mcp.server.fastmcp import FastMCP

from .common import MAX_OUTPUT_CHARS, clip, env, env_int, fail, mcp_transport_security, ok, resolve_path, run_mcp_http

mcp = FastMCP(
    "miyori-docs",
    host=env("MCP_HOST", "127.0.0.1"),
    port=env_int("DOCS_PORT", 9101),
    stateless_http=True,
    transport_security=mcp_transport_security(),
)

_READABLE = {
    ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".csv", ".json",
    ".html", ".htm", ".txt", ".md", ".rst", ".xml", ".epub", ".msg", ".ipynb",
    ".yaml", ".yml", ".log", ".ini", ".toml",
}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def _ocr_bytes(blob: bytes, mime: str, page_num: int = 1) -> tuple[str, str]:
    ocr_url = env("DOCS_OCR_URL")
    if ocr_url:
        headers = {"Authorization": f"Bearer {env('DOCS_OCR_KEY')}"} if env("DOCS_OCR_KEY") else {}
        ext = mimetypes.guess_extension(mime) or ".png"
        with httpx.Client(timeout=env_int("DOCS_OCR_TIMEOUT", 120)) as client:
            resp = client.post(ocr_url, files={"file": (f"p{page_num}{ext}", blob, mime)}, data={"page": str(page_num)}, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"DOCS_OCR_URL HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
        txt = str(data.get("markdown") or data.get("text") or data.get("content") or "").strip() if isinstance(data, dict) else str(data or "").strip()
        return (txt, "paddleocr-http")

    vision_base = env("MEDIA_BASE")
    if vision_base:
        endpoint = vision_base.rstrip("/")
        if not endpoint.endswith("/chat/completions"):
            endpoint = f"{endpoint}/chat/completions" if endpoint.endswith("/v1") else f"{endpoint}/v1/chat/completions"
        headers = {"Content-Type": "application/json"}
        if env("MEDIA_KEY"):
            headers["Authorization"] = f"Bearer {env('MEDIA_KEY')}"
        payload = {
            "model": env("MEDIA_MODEL", "qwen4-35b-a3b"),
            "stream": False,
            "temperature": 0.0,
            "max_tokens": env_int("DOCS_OCR_MAX_TOKENS", 2048),
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": f"Transcribe page {page_num} faithfully as clean Markdown. Output only the document text."},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(blob).decode('ascii')}"}},
                ],
            }],
        }
        with httpx.Client(timeout=env_int("DOCS_OCR_TIMEOUT", 120)) as client:
            resp = client.post(endpoint, json=payload, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"vision OCR HTTP {resp.status_code}: {resp.text[:300]}")
            body = resp.json()
        txt = str(((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        return (txt, "vision-ocr")

    return (f"[OCR unavailable on page {page_num}: set DOCS_OCR_URL or MEDIA_BASE]", "none")


def _call_parser_service(target: Path, page_start: int, page_end: int, ocr: str) -> str | None:
    parser_url = env("DOCS_PARSER_URL")
    if not parser_url:
        return None
    mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    headers = {"Authorization": f"Bearer {env('DOCS_PARSER_KEY')}"} if env("DOCS_PARSER_KEY") else {}
    with httpx.Client(timeout=env_int("DOCS_PARSER_TIMEOUT", 180)) as client:
        resp = client.post(
            parser_url,
            files={"file": (target.name, target.read_bytes(), mime)},
            data={"page_start": str(page_start), "page_end": str(page_end), "ocr": ocr},
            headers=headers,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"DOCS_PARSER_URL HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        blocks = []
        for idx, item in enumerate(data["pages"], start=1):
            pno = int(item.get("page") or idx) if isinstance(item, dict) else idx
            if pno < page_start or (page_end > 0 and pno > page_end):
                continue
            txt = str(item.get("markdown") or item.get("text") or item.get("content") or "") if isinstance(item, dict) else str(item or "")
            blocks.append(f"--- Page {pno} ---\n{txt.strip()}")
        return "\n\n".join(blocks)
    if isinstance(data, dict):
        return str(data.get("markdown") or data.get("text") or data.get("content") or "")
    return str(data or "")


def _converter():
    from markitdown import MarkItDown

    return MarkItDown()


def _format_size_limit(size_limit: int):
    if size_limit < 1024 * 1024:
        return f"{size_limit} bytes"
    mb = size_limit / (1024 * 1024)
    return f"{int(mb)} MB" if size_limit % (1024 * 1024) == 0 else f"{mb:.2f} MB"


_ZIP_BASED_EXTS = frozenset({".docx", ".xlsx", ".pptx", ".epub"})
_UNSAFE_XML_DTD_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_MAX_EMBED_IMAGE_BYTES = 16 * 1024 * 1024


def _reject_xml_dtd_or_entity(raw_xml: bytes, member_name: str) -> None:
    import xml.parsers.expat as expat

    for enc in ("utf-8", "utf-16"):
        try:
            decoded = raw_xml.decode(enc, errors="ignore")
        except UnicodeError:
            continue
        if _UNSAFE_XML_DTD_RE.search(decoded):
            raise ValueError(f"unsafe XML DTD/ENTITY declaration in {member_name!r}")

    parser = expat.ParserCreate()

    def _forbid(*_args, **_kwargs):
        raise ValueError(f"unsafe XML DTD/ENTITY declaration in {member_name!r}")

    parser.StartDoctypeDeclHandler = _forbid
    parser.EntityDeclHandler = _forbid
    parser.UnparsedEntityDeclHandler = _forbid
    try:
        parser.Parse(raw_xml, True)
    except ValueError:
        raise
    except expat.ExpatError:
        pass


def _check_zip_archive_safety(target: Path) -> None:
    """Reject ZIP bombs (streaming actual bytes) and XML DTD/ENTITY payloads before MarkItDown."""
    if target.suffix.lower() not in _ZIP_BASED_EXTS and not zipfile.is_zipfile(target):
        return
    max_entries = env_int("DOCS_MAX_ZIP_ENTRIES", 2000)
    max_uncompressed = env_int("DOCS_MAX_UNCOMPRESSED_BYTES", 100 * 1024 * 1024)
    max_xml_entry = env_int("DOCS_MAX_XML_ENTRY_BYTES", 20 * 1024 * 1024)
    try:
        zf = zipfile.ZipFile(target, "r")
    except zipfile.BadZipFile:
        return
    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise ValueError(f"archive has too many entries ({len(infos)} > {max_entries})")
        total_actual = 0
        total_compressed = 0
        for info in infos:
            total_compressed += max(0, int(info.compress_size))
            if info.is_dir():
                continue
            low_name = info.filename.lower()
            is_xml = low_name.endswith((".xml", ".rels"))
            member_buf: bytearray | None = bytearray() if is_xml else None
            member_actual = 0
            with zf.open(info, "r") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    member_actual += len(chunk)
                    total_actual += len(chunk)
                    if total_actual > max_uncompressed:
                        raise ValueError(
                            f"archive uncompressed size exceeds {_format_size_limit(max_uncompressed)} limit"
                        )
                    if is_xml:
                        if member_actual > max_xml_entry:
                            raise ValueError(f"XML member {info.filename!r} exceeds safe size limit")
                        assert member_buf is not None
                        member_buf.extend(chunk)
            if is_xml and member_buf:
                _reject_xml_dtd_or_entity(bytes(member_buf), info.filename)
        if total_actual > 10 * 1024 * 1024 and total_compressed > 0:
            if (total_actual / total_compressed) > 100.0:
                raise ValueError("archive compression ratio exceeds safe decompression limit")


@mcp.tool()
def doc_read(path: str, max_chars: int = 0) -> str:
    """Read a document and return its text.

    Converts pdf, docx, xlsx, pptx, html, epub and plain text to text first. Large
    documents are clipped with an explicit marker, never silently truncated.

    Args:
        path: File inside the workspace (relative or absolute under an allowed root).
        max_chars: Optional cap; 0 uses MAX_OUTPUT_CHARS.
    """
    try:
        target = resolve_path(path, must_exist=True)
        if target.is_dir():
            return fail("path is a directory, use doc_list", path=str(target))
        if target.suffix.lower() not in _READABLE:
            return fail(f"unsupported extension {target.suffix!r}", path=str(target))
        size_limit = env_int("DOCS_MAX_INPUT_BYTES", 52428800)
        if target.stat().st_size > size_limit:
            return fail(f"file larger than DOCS_MAX_INPUT_BYTES ({size_limit})", path=str(target))

        if target.suffix.lower() in {".txt", ".md", ".rst", ".log", ".ini", ".toml", ".yaml", ".yml", ".json", ".xml", ".csv"}:
            text = target.read_text(encoding="utf-8", errors="replace")
        else:
            _check_zip_archive_safety(target)
            text = _converter().convert(str(target)).text_content or ""

        eff_max = min(max(1, int(max_chars)), MAX_OUTPUT_CHARS) if max_chars and int(max_chars) > 0 else MAX_OUTPUT_CHARS
        return clip(
            f"# {target.name}\n\n{text}",
            eff_max,
        )
    except Exception as exc:  # noqa: BLE001 - the model reads the error and retries
        return fail(f"{type(exc).__name__}: {exc}", path=path)


@mcp.tool()
def doc_write(path: str, content: str, format: str = "md", overwrite: bool = False) -> str:
    """Create or replace a document.

    Args:
        path: Destination inside the workspace.
        content: Markdown by default; plain text for format=txt.
        format: md | txt | html | docx | json.
        overwrite: Must be True to replace an existing file.
    """
    try:
        fmt = (format or "md").lower().lstrip(".")
        ext_map = {
            "md": (".md", {".md", ".markdown"}),
            "markdown": (".md", {".md", ".markdown"}),
            "txt": (".txt", {".txt"}),
            "text": (".txt", {".txt"}),
            "html": (".html", {".html", ".htm"}),
            "htm": (".html", {".html", ".htm"}),
            "json": (".json", {".json"}),
            "docx": (".docx", {".docx"}),
        }
        if fmt not in ext_map:
            return fail(f"unsupported format {format!r}")
        canonical_ext, valid_exts = ext_map[fmt]

        base_target = resolve_path(path)
        if base_target.exists() and base_target.is_dir():
            return fail("destination path is a directory", path=str(base_target))
        known_doc_exts = {"", canonical_ext, ".md", ".markdown", ".txt", ".html", ".htm", ".json", ".csv", ".docx"}
        if base_target.suffix.lower() in valid_exts:
            target = base_target
        elif base_target.suffix.lower() in known_doc_exts:
            target = base_target.with_suffix(canonical_ext)
        else:
            target = Path(f"{base_target}{canonical_ext}")
        # Re-validate after suffix normalization so root boundaries still hold.
        target = resolve_path(str(target))
        if target.exists() and not overwrite:
            return fail("file exists; pass overwrite=true to replace", path=str(target))
        target.parent.mkdir(parents=True, exist_ok=True)

        if fmt in {"md", "markdown", "txt", "text"}:
            target.write_text(content, encoding="utf-8")
        elif fmt in {"html", "htm"}:
            target.write_text(
                "<!doctype html><meta charset=\"utf-8\">\n" + content, encoding="utf-8"
            )
        elif fmt == "json":
            import json as _json

            target.write_text(
                _json.dumps(_json.loads(content), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        elif fmt == "docx":
            from docx import Document

            target = target.with_suffix(".docx")
            doc = Document()
            for block in content.split("\n\n"):
                block = block.strip()
                if not block:
                    continue
                if block.startswith("### "):
                    doc.add_heading(block[4:], level=3)
                elif block.startswith("## "):
                    doc.add_heading(block[3:], level=2)
                elif block.startswith("# "):
                    doc.add_heading(block[2:], level=1)
                elif block.startswith(("- ", "* ")):
                    for line in block.splitlines():
                        text = line[2:].strip() if line[:2] in {"- ", "* "} else line.strip()
                        if text:
                            doc.add_paragraph(text, style="List Bullet")
                else:
                    doc.add_paragraph(block)
            doc.save(str(target))

        return ok(path=str(target), bytes=target.stat().st_size, format=fmt)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", path=path)


@mcp.tool()
def doc_list(path: str = ".", recursive: bool = False, limit: int = 200) -> str:
    """List documents under a directory.

    Args:
        path: Directory inside the workspace.
        recursive: Walk subdirectories.
        limit: Maximum entries returned.
    """
    try:
        root = resolve_path(path, must_exist=True)
        if not root.is_dir():
            return fail("not a directory", path=str(root))
        eff_limit = max(1, min(int(limit or 200), 1000))
        walker = root.rglob("*") if recursive else root.iterdir()
        entries = []
        root_resolved = root.resolve()
        for item in walker:
            if len(entries) >= eff_limit:
                break
            try:
                resolved_item = item.resolve()
                if not resolved_item.is_relative_to(root_resolved):
                    continue
                if resolved_item.is_dir():
                    continue
                entries.append(
                    {
                        "path": str(item.relative_to(root)),
                        "bytes": resolved_item.stat().st_size,
                        "ext": item.suffix.lower(),
                    }
                )
            except OSError:
                continue
        entries.sort(key=lambda e: e["path"])
        return ok(root=str(root), count=len(entries), entries=entries)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", path=path)


@mcp.tool()
def doc_convert(source: str, destination: str, overwrite: bool = False) -> str:
    """Convert one document into another format using the destination extension.

    Args:
        source: Existing file.
        destination: Output path; the extension decides the format.
        overwrite: Must be True to replace an existing file.
    """
    try:
        src = resolve_path(source, must_exist=True)
        if src.is_dir():
            return fail("source path is a directory", source=str(src))
        size_limit = env_int("DOCS_MAX_INPUT_BYTES", 50 * 1024 * 1024)
        if src.stat().st_size > size_limit:
            return fail(f"file exceeds {_format_size_limit(size_limit)} limit", source=str(src))
        dst = resolve_path(destination)
        if dst.exists() and not overwrite:
            return fail("destination exists; pass overwrite=true", path=str(dst))

        suffix = dst.suffix.lower()
        if suffix in {".md", ".txt", ".html"}:
            _check_zip_archive_safety(src)
            text = _converter().convert(str(src)).text_content or ""
            if suffix == ".html":
                text = f"<!doctype html><meta charset=\"utf-8\">\n<pre>{html.escape(text)}</pre>"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(text, encoding="utf-8")
        else:
            return fail(
                "only .md, .txt and .html destinations are supported; "
                "for docx use doc_write with format=docx"
            )
        return ok(source=str(src), path=str(dst), bytes=dst.stat().st_size)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", source=source)


@mcp.tool()
def doc_parse(
    path: str,
    page_start: int = 1,
    page_end: int = 0,
    ocr: str = "auto",
    max_chars: int = 0,
) -> str:
    """Parse a PDF, Office document, or image with ``--- Page N ---`` markers and optional OCR."""
    try:
        target = resolve_path(path, must_exist=True)
        if target.is_dir():
            return fail("path is a directory, use doc_list", path=str(target))
        size_limit = env_int("DOCS_MAX_INPUT_BYTES", 50 * 1024 * 1024)
        if target.stat().st_size > size_limit:
            return fail(f"file exceeds {_format_size_limit(size_limit)} limit", path=str(target))
        ext = target.suffix.lower()
        if ext not in (_READABLE | _IMAGE_EXTS):
            return fail(f"unsupported extension {ext!r}", path=str(target))

        start = max(1, int(page_start or 1))
        req_end = int(page_end or 0)
        eff_max_chars = (
            min(max(1, int(max_chars)), MAX_OUTPUT_CHARS)
            if max_chars and int(max_chars) > 0
            else MAX_OUTPUT_CHARS
        )
        max_pages = max(1, min(env_int("DOCS_MAX_PAGES", 300), 1000))
        max_ocr_pages = max(1, env_int("DOCS_OCR_MAX_PAGES", 25))
        cap_end = start + max_ocr_pages - 1
        eff_end = (min(req_end, cap_end) if req_end > 0 else cap_end) if ocr == "force" else req_end

        parsed = _call_parser_service(target, start, eff_end, ocr)
        if parsed is not None:
            parser_notice = ""
            if ocr == "force" and ext not in _IMAGE_EXTS:
                hit_cap = (req_end > cap_end) or (
                    req_end == 0 and (f"--- Page {eff_end} ---" in parsed or "--- Page " not in parsed)
                )
                if hit_cap:
                    parser_notice = (
                        f"\n\n[OCR page cap reached: processed pages {start}..{eff_end}; "
                        f"pass page_start={eff_end + 1} to continue]"
                    )
            return clip(f"# {target.name}\n\n{parsed}{parser_notice}", eff_max_chars)

        if ext in _IMAGE_EXTS:
            mime = mimetypes.guess_type(target.name)[0] or "image/png"
            txt = "[OCR skipped on page 1 (ocr=off)]" if ocr == "off" else _ocr_bytes(target.read_bytes(), mime, 1)[0]
            return clip(f"# {target.name}\n\n--- Page 1 ---\n{txt}", eff_max_chars)

        if ext == ".pdf":
            try:
                import pypdf  # type: ignore

                reader = pypdf.PdfReader(str(target))
                total = len(reader.pages)
                req_last = min(total, req_end) if req_end > 0 else total
                last = min(req_last, start + max_pages - 1)
                ocr_cap_notice = ""
                if req_last > last:
                    ocr_cap_notice = (
                        f"\n\n[PDF page cap reached: showing pages {start}..{last} of {total}; "
                        f"pass page_start={last + 1} to continue]"
                    )
                if ocr == "force" and last > cap_end:
                    last = cap_end
                    ocr_cap_notice = (
                        f"\n\n[OCR page cap reached: processed pages {start}..{last} of {total}; "
                        f"pass page_start={last + 1} to continue]"
                    )
                ocr_pages_done = 0
                first_ocr_skipped: int | None = None
                blocks = []
                for pno in range(start, last + 1):
                    page = reader.pages[pno - 1]
                    txt = (page.extract_text() or "").strip()
                    if (ocr == "force") or (ocr == "auto" and len(txt) < 40):
                        imgs = list(getattr(page, "images", []) or [])
                        if imgs:
                            if ocr == "auto" and ocr_pages_done >= max_ocr_pages:
                                if first_ocr_skipped is None:
                                    first_ocr_skipped = pno
                            else:
                                img_blob = bytes(imgs[0].data)
                                if len(img_blob) > _MAX_EMBED_IMAGE_BYTES:
                                    blocks.append(f"--- Page {pno} ---\n{txt or '[Embedded image exceeds safe size limit]'}")
                                    continue
                                if img_blob.startswith(b"\xff\xd8\xff"):
                                    img_mime = "image/jpeg"
                                elif img_blob.startswith(b"\x89PNG\r\n\x1a\n"):
                                    img_mime = "image/png"
                                elif img_blob.startswith(b"\x00\x00\x00\x0cjP  "):
                                    img_mime = "image/jp2"
                                else:
                                    img_mime = mimetypes.guess_type(getattr(imgs[0], "name", "") or "")[0] or "image/png"
                                ocr_txt, backend = _ocr_bytes(img_blob, img_mime, pno)
                                if ocr == "auto":
                                    ocr_pages_done += 1
                                if backend != "none":
                                    txt = f"{txt}\n\n{ocr_txt}".strip() if txt and ocr_txt else (ocr_txt or txt)
                                elif not txt:
                                    txt = ocr_txt
                    blocks.append(f"--- Page {pno} ---\n{txt}")
                if first_ocr_skipped is not None:
                    ocr_cap_notice = (
                        f"\n\n[OCR page cap reached: ran OCR on {ocr_pages_done} pages (cap {max_ocr_pages}); "
                        f"OCR skipped starting at page {first_ocr_skipped} of {total} "
                        f"(plain text still extracted); pass page_start={first_ocr_skipped} to continue OCR]"
                    )
                return clip(f"# {target.name}\n\n" + "\n\n".join(blocks) + ocr_cap_notice, eff_max_chars)
            except ImportError:
                pass

        _check_zip_archive_safety(target)
        text = _converter().convert(str(target)).text_content or ""
        return clip(f"# {target.name}\n\n--- Page 1 ---\n{text}", eff_max_chars)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", path=path)


@mcp.tool()
def doc_ocr(path: str, page_start: int = 1, page_end: int = 0, max_chars: int = 0) -> str:
    """Run OCR on a scanned image or PDF pages via DOCS_OCR_URL (PaddleOCR) or MEDIA_BASE Vision."""
    return doc_parse(path=path, page_start=page_start, page_end=page_end, ocr="force", max_chars=max_chars)


if __name__ == "__main__":
    run_mcp_http(mcp, host=env("MCP_HOST", "127.0.0.1"), port=env_int("DOCS_PORT", 9101))
