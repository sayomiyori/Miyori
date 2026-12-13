"""Document server: read, write, convert, list.

The model should never have to ask a human to unzip a docx. Everything goes through
MarkItDown on the way in, and out as markdown unless the user asked for a specific format.
"""

from __future__ import annotations

import html
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .common import clip, env, env_int, fail, ok, resolve_path

mcp = FastMCP(
    "miyori-docs",
    host=env("MCP_HOST", "0.0.0.0"),
    port=env_int("DOCS_PORT", 9101),
    stateless_http=True,
)

_READABLE = {
    ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".csv", ".json",
    ".html", ".htm", ".txt", ".md", ".rst", ".xml", ".epub", ".msg", ".ipynb",
    ".yaml", ".yml", ".log", ".ini", ".toml",
}


def _converter():
    from markitdown import MarkItDown

    return MarkItDown()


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
            text = _converter().convert(str(target)).text_content or ""

        return clip(
            f"# {target.name}\n\n{text}",
            max_chars or None,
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
        target = (
            base_target
            if base_target.suffix.lower() in valid_exts
            else base_target.with_suffix(canonical_ext)
        )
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
        walker = root.rglob("*") if recursive else root.iterdir()
        entries = []
        for item in walker:
            if len(entries) >= limit:
                break
            try:
                if item.is_dir():
                    continue
                entries.append(
                    {
                        "path": str(item.relative_to(root)),
                        "bytes": item.stat().st_size,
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
        dst = resolve_path(destination)
        if dst.exists() and not overwrite:
            return fail("destination exists; pass overwrite=true", path=str(dst))

        suffix = dst.suffix.lower()
        if suffix in {".md", ".txt", ".html"}:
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


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
