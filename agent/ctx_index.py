"""Clean-room SQLite FTS5 BM25 Context Vault for Miyori.

Inspired by the context-externalization pattern popularized by `mksglu/context-mode`
(search-first SQLite FTS5 indexing for bulky tool outputs and source files so raw
megabytes never bloat the model's prompt window), implemented independently in
pure Python stdlib `sqlite3` under Apache-2.0 with strict per-user ownership isolation
and zero violation of Miyori's 524K non-truncation policy (ADR-0002).
"""
from __future__ import annotations

from contextlib import closing
import contextvars
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import store

_CTX_SCOPE: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar(
    "miyori_ctx_scope", default={}
)

_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


def set_ctx_scope(session_id: str = "", owner: str = "", allow_legacy: bool = False):
    return _CTX_SCOPE.set({
        "session_id": (session_id or "").strip(),
        "owner": (owner or "").strip(),
        "allow_legacy": bool(allow_legacy),
    })


def reset_ctx_scope(token: Any) -> None:
    _CTX_SCOPE.reset(token)


def current_ctx_scope() -> dict[str, Any]:
    return dict(_CTX_SCOPE.get() or {})


_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()


def _con() -> sqlite3.Connection:
    db_path = Path(store.DB)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    resolved = str(db_path.resolve())
    con = sqlite3.connect(db_path, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=15000")
    if resolved not in _INITIALIZED_DBS:
        with _INIT_LOCK:
            if resolved not in _INITIALIZED_DBS:
                con.execute("""CREATE TABLE IF NOT EXISTS ctx_sources(
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL DEFAULT '',
                    owner TEXT NOT NULL DEFAULT '',
                    label TEXT NOT NULL DEFAULT '',
                    raw_bytes INTEGER NOT NULL DEFAULT 0,
                    context_bytes INTEGER NOT NULL DEFAULT 0,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    created REAL NOT NULL)""")
                con.execute("CREATE INDEX IF NOT EXISTS ctx_src_sess ON ctx_sources(session_id, owner)")
                con.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS ctx_fts USING fts5("
                    "source_id UNINDEXED, chunk_idx UNINDEXED, session_id UNINDEXED, owner UNINDEXED, "
                    "label, body, tokenize='unicode61')"
                )
                con.commit()
                _INITIALIZED_DBS.add(resolved)
    return con


def chunk_text(text: str, max_chars: int = 1600) -> list[str]:
    """Split text cleanly along Markdown headings and line boundaries without dropping bytes."""
    if not text:
        return [""]
    lines = text.splitlines(keepends=True)
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in lines:
        is_heading = line.lstrip().startswith("#") and cur_len >= 400
        if (cur_len + len(line) > max_chars and cur) or is_heading:
            chunks.append("".join(cur))
            cur = []
            cur_len = 0
        if len(line) > max_chars:
            for i in range(0, len(line), max_chars):
                part = line[i : i + max_chars]
                if part:
                    chunks.append(part)
            continue
        cur.append(line)
        cur_len += len(line)
    if cur:
        chunks.append("".join(cur))
    return chunks or [text[:max_chars]]


def sanitize_fts_query(query: str, mode: str = "or") -> str:
    tokens = _TOKEN_RE.findall((query or "").strip())
    if not tokens:
        return ""
    quoted = [f'"{tok}"' for tok in tokens[:12]]
    if mode == "and" and len(quoted) > 1:
        return " ".join(quoted)
    return " OR ".join(quoted)


def index_text(
    text: str,
    label: str = "tool_output",
    session_id: str = "",
    owner: str = "",
    context_bytes: int | None = None,
) -> dict[str, Any]:
    raw_bytes = len((text or "").encode("utf-8", errors="replace"))
    eff_ctx_bytes = raw_bytes if context_bytes is None else max(0, int(context_bytes))
    chunks = chunk_text(text)
    sid = "ctx_" + uuid.uuid4().hex[:10]
    now = time.time()
    clean_label = (label or "source").strip()[:120]
    with closing(_con()) as con:
        con.execute(
            "insert into ctx_sources(id, session_id, owner, label, raw_bytes, context_bytes, chunk_count, created) "
            "values(?,?,?,?,?,?,?,?)",
            (sid, session_id or "", owner or "", clean_label, raw_bytes, eff_ctx_bytes, len(chunks), now),
        )
        con.executemany(
            "insert into ctx_fts(source_id, chunk_idx, session_id, owner, label, body) values(?,?,?,?,?,?)",
            [(sid, idx, session_id or "", owner or "", clean_label, ch) for idx, ch in enumerate(chunks)],
        )
        con.commit()
    return {
        "ok": True,
        "source_id": sid,
        "label": clean_label,
        "raw_bytes": raw_bytes,
        "context_bytes": eff_ctx_bytes,
        "chunks": len(chunks),
    }


def _scope_sql(
    session_id: str = "",
    owner: str | None = None,
    allow_legacy: bool = False,
    source_id: str = "",
) -> tuple[str, list[Any]]:
    wheres: list[str] = []
    args: list[Any] = []
    if source_id:
        wheres.append("source_id=?")
        args.append(source_id.strip())
    if session_id:
        wheres.append("(session_id=? OR session_id='')")
        args.append(session_id.strip())
    if owner is not None:
        if allow_legacy:
            wheres.append("(owner=? OR owner='')")
            args.append(owner)
        else:
            wheres.append("owner=?")
            args.append(owner)
    return (" AND ".join(wheres)) if wheres else "1=1", args


def search(
    query: str,
    session_id: str = "",
    owner: str | None = None,
    allow_legacy: bool = False,
    source_id: str = "",
    limit: int = 5,
) -> dict[str, Any]:
    lim = max(1, min(int(limit), 12))
    filter_sql, fargs = _scope_sql(session_id=session_id, owner=owner, allow_legacy=allow_legacy, source_id=source_id)
    tokens = _TOKEN_RE.findall((query or "").strip())

    with closing(_con()) as con:
        if not tokens:
            rows = con.execute(
                f"SELECT source_id, chunk_idx, label, body FROM ctx_fts WHERE {filter_sql} "
                "ORDER BY chunk_idx ASC LIMIT ?",
                [*fargs, lim],
            ).fetchall()
            hits = [
                {
                    "source_id": r["source_id"],
                    "chunk": int(r["chunk_idx"]),
                    "label": r["label"],
                    "snippet": str(r["body"])[:800],
                }
                for r in rows
            ]
            return {"ok": True, "query": query, "hits": hits, "count": len(hits)}

        rows = []
        if len(tokens) > 1:
            q_and = sanitize_fts_query(query, mode="and")
            if q_and:
                rows = con.execute(
                    f"SELECT source_id, chunk_idx, label, body, bm25(ctx_fts) AS rank "
                    f"FROM ctx_fts WHERE ctx_fts MATCH ? AND {filter_sql} ORDER BY rank LIMIT ?",
                    [q_and, *fargs, lim],
                ).fetchall()
        if not rows:
            q_or = sanitize_fts_query(query, mode="or")
            if q_or:
                rows = con.execute(
                    f"SELECT source_id, chunk_idx, label, body, bm25(ctx_fts) AS rank "
                    f"FROM ctx_fts WHERE ctx_fts MATCH ? AND {filter_sql} ORDER BY rank LIMIT ?",
                    [q_or, *fargs, lim],
                ).fetchall()

    hits = [
        {
            "source_id": r["source_id"],
            "chunk": int(r["chunk_idx"]),
            "label": r["label"],
            "score": round(-float(r["rank"]), 4),
            "snippet": str(r["body"])[:800],
        }
        for r in rows
    ]
    return {"ok": True, "query": query, "hits": hits, "count": len(hits)}


def stats(
    session_id: str = "",
    owner: str | None = None,
    allow_legacy: bool = False,
) -> dict[str, Any]:
    wheres: list[str] = []
    args: list[Any] = []
    if session_id:
        wheres.append("(session_id=? OR session_id='')")
        args.append(session_id.strip())
    if owner is not None:
        if allow_legacy:
            wheres.append("(owner=? OR owner='')")
            args.append(owner)
        else:
            wheres.append("owner=?")
            args.append(owner)
    where_sql = ("WHERE " + " AND ".join(wheres)) if wheres else ""
    with closing(_con()) as con:
        row = con.execute(
            f"SELECT COUNT(*) AS cnt, COALESCE(SUM(raw_bytes), 0) AS raw_b, "
            f"COALESCE(SUM(context_bytes), 0) AS ctx_b, COALESCE(SUM(chunk_count), 0) AS ch "
            f"FROM ctx_sources {where_sql}",
            args,
        ).fetchone()
    raw_b = int(row["raw_b"])
    ctx_b = int(row["ctx_b"])
    saved = max(0, raw_b - ctx_b)
    pct = round((saved / raw_b) * 100.0, 1) if raw_b > 0 else 0.0
    return {
        "ok": True,
        "sources": int(row["cnt"]),
        "chunks": int(row["ch"]),
        "raw_bytes": raw_b,
        "context_bytes": ctx_b,
        "saved_bytes": saved,
        "saved_pct": pct,
    }


def purge(
    owner: str | None = None,
    session_id: str = "",
    allow_legacy: bool = False,
) -> int:
    filter_sql, args = _scope_sql(session_id=session_id, owner=owner, allow_legacy=allow_legacy)
    with closing(_con()) as con:
        cur = con.execute(f"DELETE FROM ctx_sources WHERE {filter_sql}", args)
        con.execute(f"DELETE FROM ctx_fts WHERE {filter_sql}", args)
        con.commit()
        return max(0, int(cur.rowcount or 0))
