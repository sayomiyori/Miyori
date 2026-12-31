"""Clean-room SQLite FTS5 BM25 Context Vault for Miyori.

Inspired by the context-externalization pattern popularized by `mksglu/context-mode`
(search-first SQLite FTS5 indexing for bulky tool outputs and source files so raw
megabytes never bloat the model's prompt window), implemented independently in
pure Python stdlib `sqlite3` under Apache-2.0 with strict per-user ownership isolation
and zero violation of Miyori's 524K non-truncation policy (ADR-0002).
"""
from __future__ import annotations

import array
import atexit
import contextlib
from contextlib import closing
import contextvars
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx

from . import security, store

_CTX_SCOPE: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar(
    "miyori_ctx_scope", default={}
)

_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


def set_ctx_scope(session_id: str = "", owner: str | None = "", allow_legacy: bool = False):
    return _CTX_SCOPE.set({
        "session_id": (session_id or "").strip(),
        "owner": None if owner is None else str(owner).strip(),
        "allow_legacy": bool(allow_legacy),
    })


def reset_ctx_scope(token: Any) -> None:
    _CTX_SCOPE.reset(token)


def current_ctx_scope() -> dict[str, Any]:
    return dict(_CTX_SCOPE.get() or {})


_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()
_INITIALIZED_TOKENS: dict[str, Any] = {}
_ORIG_SYNC_CLIENT = httpx.Client
_SYNC_HTTP_LOCK = threading.Lock()
_SYNC_HTTP_CLIENTS: dict[tuple[bool, float], httpx.Client] = {}


@contextlib.contextmanager
def _sync_http_client(url: str, *, timeout: float = 15.0):
    trust_env = not security.is_local_url(url)
    eff_timeout = float(timeout)
    if httpx.Client is not _ORIG_SYNC_CLIENT:
        with httpx.Client(trust_env=trust_env, timeout=eff_timeout) as cli:
            yield cli
        return
    key = (trust_env, eff_timeout)
    with _SYNC_HTTP_LOCK:
        cli = _SYNC_HTTP_CLIENTS.get(key)
        if cli is None or cli.is_closed:
            cli = _ORIG_SYNC_CLIENT(
                trust_env=trust_env,
                timeout=eff_timeout,
                cookies=security.noop_cookie_jar(),
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
            )
            _SYNC_HTTP_CLIENTS[key] = cli
    yield cli


def shutdown_http_clients() -> None:
    with _SYNC_HTTP_LOCK:
        clients = list(_SYNC_HTTP_CLIENTS.values())
        _SYNC_HTTP_CLIENTS.clear()
    for cli in clients:
        with contextlib.suppress(Exception):
            cli.close()


atexit.register(shutdown_http_clients)


def _encode_vec_blob(vec: list[float]) -> bytes:
    arr = array.array("f", vec)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def _decode_vec_row(vec_blob: Any, vec_json: Any) -> array.array | list[float] | None:
    if vec_blob:
        raw = bytes(vec_blob)
        if len(raw) >= 4 and len(raw) % 4 == 0:
            arr = array.array("f")
            arr.frombytes(raw)
            if sys.byteorder != "little":
                arr.byteswap()
            return arr
    if vec_json:
        try:
            parsed = json.loads(vec_json)
            if isinstance(parsed, list) and parsed:
                return parsed
        except ValueError:
            return None
    return None


def close_thread_connections():
    """Close any thread-local pooled SQLite connection held on this thread."""
    store.close_thread_connections()


def __getattr__(name: str):
    if name == "_CTX_TLS":
        return store._TLS
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _con():
    db_path = Path(store.DB)
    resolved = str(db_path.resolve())
    con = store._con()
    cur_tok = store.db_init_token(resolved)
    try:
        if resolved not in _INITIALIZED_DBS or _INITIALIZED_TOKENS.get(resolved) != cur_tok:
            with _INIT_LOCK:
                if resolved not in _INITIALIZED_DBS or _INITIALIZED_TOKENS.get(resolved) != cur_tok:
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
                    con.execute("""CREATE TABLE IF NOT EXISTS ctx_chunk_meta(
                        source_id TEXT NOT NULL,
                        chunk_idx INTEGER NOT NULL,
                        line_start INTEGER NOT NULL DEFAULT 1,
                        line_end INTEGER NOT NULL DEFAULT 1,
                        page INTEGER,
                        PRIMARY KEY(source_id, chunk_idx))""")
                    con.execute("""CREATE TABLE IF NOT EXISTS ctx_chunk_vec(
                        source_id TEXT NOT NULL,
                        chunk_idx INTEGER NOT NULL,
                        owner TEXT NOT NULL DEFAULT '',
                        session_id TEXT NOT NULL DEFAULT '',
                        model TEXT NOT NULL DEFAULT '',
                        dim INTEGER NOT NULL DEFAULT 0,
                        vec_json TEXT NOT NULL DEFAULT '',
                        vec_blob BLOB,
                        PRIMARY KEY(source_id, chunk_idx))""")
                    vec_cols = {r[1] for r in con.execute("PRAGMA table_info(ctx_chunk_vec)").fetchall()}
                    added_scope_col = False
                    for col, ddl in (
                        ("owner", "TEXT NOT NULL DEFAULT ''"),
                        ("session_id", "TEXT NOT NULL DEFAULT ''"),
                        ("vec_blob", "BLOB"),
                    ):
                        if col not in vec_cols:
                            con.execute(f"ALTER TABLE ctx_chunk_vec ADD COLUMN {col} {ddl}")
                            if col in ("owner", "session_id"):
                                added_scope_col = True
                    if added_scope_col:
                        con.execute(
                            "UPDATE ctx_chunk_vec "
                            "SET owner = COALESCE((SELECT s.owner FROM ctx_sources s WHERE s.id = ctx_chunk_vec.source_id), ''), "
                            "    session_id = COALESCE((SELECT s.session_id FROM ctx_sources s WHERE s.id = ctx_chunk_vec.source_id), '') "
                            "WHERE owner = '' AND session_id = '' "
                            "  AND EXISTS (SELECT 1 FROM ctx_sources s WHERE s.id = ctx_chunk_vec.source_id AND (s.owner != '' OR s.session_id != ''))"
                        )
                    con.execute("CREATE INDEX IF NOT EXISTS ctx_vec_scope ON ctx_chunk_vec(owner, session_id, source_id)")
                    con.commit()
                    _INITIALIZED_DBS.add(resolved)
                    _INITIALIZED_TOKENS[resolved] = cur_tok
        return con
    except Exception:
        con.close()
        raise


_PAGE_MARKER_RE = re.compile(r"^\s*(?:---|===)\s*Page\s+(\d+)\s*(?:---|===)\s*$", re.IGNORECASE)


def chunk_text_with_meta(text: str, max_chars: int = 1600) -> list[dict[str, Any]]:
    """Split text cleanly along headings and line boundaries, preserving 1-based lines & pages."""
    if not text:
        return [{"body": "", "line_start": 1, "line_end": 1, "page": None}]
    lines = text.splitlines(keepends=True)
    chunks: list[dict[str, Any]] = []
    cur: list[str] = []
    cur_len = 0
    cur_line_start = 1
    cur_page: int | None = None
    chunk_page: int | None = None
    line_no = 1

    def _flush(end_line: int) -> None:
        if cur:
            chunks.append({
                "body": "".join(cur),
                "line_start": cur_line_start,
                "line_end": max(cur_line_start, end_line),
                "page": chunk_page,
            })

    for idx, line in enumerate(lines):
        lineno = idx + 1
        if "\f" in line:
            cur_page = (cur_page or 1) + line.count("\f") if cur_page or chunks or cur else 2
        pm = _PAGE_MARKER_RE.match(line.strip())
        if pm:
            cur_page = int(pm.group(1))
            if cur:
                _flush(lineno - 1)
                cur = []
                cur_len = 0
                cur_line_start = lineno
                chunk_page = cur_page

        is_heading = line.lstrip().startswith("#") and cur_len >= 400
        if (cur_len + len(line) > max_chars and cur) or is_heading:
            _flush(lineno - 1)
            cur = []
            cur_len = 0
            cur_line_start = lineno
            chunk_page = cur_page

        if not cur:
            cur_line_start = lineno
            chunk_page = cur_page

        if len(line) > max_chars:
            _flush(lineno - 1)
            cur = []
            cur_len = 0
            for i in range(0, len(line), max_chars):
                part = line[i : i + max_chars]
                if part:
                    chunks.append({
                        "body": part,
                        "line_start": lineno,
                        "line_end": lineno,
                        "page": cur_page,
                    })
            cur_line_start = lineno + 1
            chunk_page = cur_page
            continue

        cur.append(line)
        cur_len += len(line)
        line_no = lineno

    _flush(line_no)
    return chunks or [{"body": text[:max_chars], "line_start": 1, "line_end": 1, "page": None}]


def sanitize_fts_query(query: str, mode: str = "or") -> str:
    tokens = _TOKEN_RE.findall((query or "").strip())
    if not tokens:
        return ""
    quoted = [f'"{tok}"' for tok in tokens[:12]]
    if mode == "and" and len(quoted) > 1:
        return " ".join(quoted)
    return " OR ".join(quoted)


def _normalize_vec(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm <= 0.0:
        return []
    return [float(x) / norm for x in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def _embed_texts(
    texts: list[str],
    embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
) -> tuple[str, list[list[float]]] | None:
    if not texts:
        return None
    if embed_fn is not None:
        raw_vecs = embed_fn(texts)
        if not isinstance(raw_vecs, list) or len(raw_vecs) != len(texts):
            return None
        return "custom", [_normalize_vec([float(v) for v in vec]) for vec in raw_vecs]

    base = os.environ.get("MIYORI_EMBED_BASE", "").strip().rstrip("/")
    if not base:
        return None
    model = os.environ.get("MIYORI_EMBED_MODEL", "Qwen3-Embedding").strip() or "Qwen3-Embedding"
    api_key = (os.environ.get("MIYORI_EMBED_API_KEY") or os.environ.get("MIYORI_RETRIEVAL_TOKEN") or "").strip()
    headers = {"content-type": "application/json"}
    if api_key:
        headers["authorization"] = f"Bearer {api_key}"
    url = base if base.endswith("/embeddings") else f"{base}/embeddings"
    try:
        with _sync_http_client(url, timeout=15.0) as client:
            resp = client.post(url, json={"model": model, "input": texts}, headers=headers)
            if resp.status_code >= 400:
                return None
            payload = resp.json()
    except (httpx.HTTPError, ValueError):
        return None
    data = payload.get("data")
    if not isinstance(data, list) or len(data) != len(texts):
        return None
    ordered = sorted(data, key=lambda d: int(d.get("index", 0)) if isinstance(d, dict) else 0)
    vecs: list[list[float]] = []
    for item in ordered:
        emb = item.get("embedding") if isinstance(item, dict) else None
        if not isinstance(emb, list) or not emb:
            return None
        vecs.append(_normalize_vec([float(v) for v in emb]))
    return model, vecs


def _rerank_hits(
    query: str,
    hits: list[dict[str, Any]],
    rerank_fn: Callable[[str, list[dict[str, Any]]], list[float]] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    if not hits:
        return hits, False
    if rerank_fn is not None:
        scores = rerank_fn(query, hits)
        if isinstance(scores, list) and len(scores) == len(hits):
            scored = []
            for h, sc in zip(hits, scores):
                item = dict(h)
                item["rerank_score"] = round(float(sc), 4)
                scored.append(item)
            scored.sort(key=lambda x: x["rerank_score"], reverse=True)
            return scored, True
        return hits, False

    base = os.environ.get("MIYORI_RERANK_BASE", "").strip().rstrip("/")
    if not base:
        return hits, False
    model = os.environ.get("MIYORI_RERANK_MODEL", "Qwen3-Reranker").strip() or "Qwen3-Reranker"
    api_key = (os.environ.get("MIYORI_RERANK_API_KEY") or os.environ.get("MIYORI_RETRIEVAL_TOKEN") or "").strip()
    headers = {"content-type": "application/json"}
    if api_key:
        headers["authorization"] = f"Bearer {api_key}"
    url = base if base.endswith("/rerank") else f"{base}/rerank"
    docs = [str(h.get("snippet") or "") for h in hits]
    try:
        with _sync_http_client(url, timeout=15.0) as client:
            resp = client.post(
                url,
                json={"model": model, "query": query, "documents": docs, "top_n": len(docs)},
                headers=headers,
            )
            if resp.status_code >= 400:
                return hits, False
            payload = resp.json()
    except (httpx.HTTPError, ValueError):
        return hits, False
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        return hits, False
    reranked: list[dict[str, Any]] = []
    seen: set[int] = set()
    for entry in results:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        if isinstance(idx, int) and 0 <= idx < len(hits) and idx not in seen:
            seen.add(idx)
            item = dict(hits[idx])
            item["rerank_score"] = round(float(entry.get("relevance_score", 0.0)), 4)
            reranked.append(item)
    for idx, h in enumerate(hits):
        if idx not in seen:
            reranked.append(dict(h))
    return reranked, True


def _qdrant_url() -> str:
    return os.environ.get("MIYORI_QDRANT_URL", "").strip().rstrip("/")


def _qdrant_collection() -> str:
    return os.environ.get("MIYORI_QDRANT_COLLECTION", "miyori_ctx").strip() or "miyori_ctx"


def _qdrant_headers() -> dict[str, str]:
    headers = {"content-type": "application/json"}
    key = os.environ.get("MIYORI_QDRANT_API_KEY", "").strip()
    if key:
        headers["api-key"] = key
    return headers


def _qdrant_point_id(source_id: str, chunk_idx: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"miyori:ctx:{source_id}:{chunk_idx}"))


def _qdrant_ensure_collection(client: httpx.Client, base: str, col: str, dim: int, headers: dict[str, str]) -> bool:
    resp = client.get(f"{base}/collections/{col}", headers=headers)
    if resp.status_code == 200:
        try:
            body = resp.json() if getattr(resp, "content", None) else {}
        except ValueError:
            body = {}
        vectors_cfg = (((body.get("result") or {}).get("config") or {}).get("params") or {}).get("vectors")
        existing_size = vectors_cfg.get("size") if isinstance(vectors_cfg, dict) else None
        if isinstance(existing_size, int) and existing_size > 0 and existing_size != int(dim):
            raise RuntimeError(
                f"Qdrant collection '{col}' vector dimension mismatch: expected {int(dim)}, got {existing_size}"
            )
        return True
    if resp.status_code != 404:
        return False
    put_resp = client.put(
        f"{base}/collections/{col}",
        json={"vectors": {"size": int(dim), "distance": "Cosine"}},
        headers=headers,
    )
    return put_resp.status_code < 400


def _qdrant_filter(
    *,
    session_id: str = "",
    owner: str | None = None,
    allow_legacy: bool = False,
    source_id: str = "",
    exact_session: bool = False,
) -> dict[str, Any] | None:
    must: list[dict[str, Any]] = []
    if source_id and source_id.strip():
        must.append({"key": "source_id", "match": {"value": source_id.strip()}})
    if session_id and session_id.strip():
        if exact_session:
            must.append({"key": "session_id", "match": {"value": session_id.strip()}})
        else:
            must.append({
                "should": [
                    {"key": "session_id", "match": {"value": session_id.strip()}},
                    {"key": "session_id", "match": {"value": ""}},
                ]
            })
    if owner is not None:
        if allow_legacy:
            must.append({
                "should": [
                    {"key": "owner", "match": {"value": owner}},
                    {"key": "owner", "match": {"value": ""}},
                ]
            })
        else:
            must.append({"key": "owner", "match": {"value": owner}})
    return {"must": must} if must else None


def _qdrant_upsert(
    sid: str,
    session_id: str,
    owner: str,
    label: str,
    chunks: list[dict[str, Any]],
    vecs: list[list[float]],
) -> bool:
    base = _qdrant_url()
    if not base or not vecs:
        return False
    first_dim = next((len(v) for v in vecs if v), 0)
    if first_dim <= 0:
        return False
    col = _qdrant_collection()
    headers = _qdrant_headers()
    points = [
        {
            "id": _qdrant_point_id(sid, idx),
            "vector": vec,
            "payload": {
                "source_id": sid,
                "chunk_idx": idx,
                "session_id": session_id or "",
                "owner": owner or "",
                "label": label,
                "body": ch["body"],
            },
        }
        for idx, (ch, vec) in enumerate(zip(chunks, vecs))
        if vec
    ]
    if not points:
        return False
    try:
        with _sync_http_client(base, timeout=15.0) as client:
            if not _qdrant_ensure_collection(client, base, col, first_dim, headers):
                return False
            resp = client.put(
                f"{base}/collections/{col}/points?wait=true",
                json={"points": points},
                headers=headers,
            )
            return resp.status_code < 400
    except (httpx.HTTPError, ValueError):
        return False


def _qdrant_search(
    q_vec: list[float],
    *,
    session_id: str = "",
    owner: str | None = None,
    allow_legacy: bool = False,
    source_id: str = "",
    limit: int = 15,
) -> list[tuple[float, dict[str, Any]]] | None:
    base = _qdrant_url()
    if not base or not q_vec:
        return None
    col = _qdrant_collection()
    headers = _qdrant_headers()
    body: dict[str, Any] = {
        "vector": q_vec,
        "limit": max(1, int(limit)),
        "with_payload": True,
    }
    q_filter = _qdrant_filter(
        session_id=session_id,
        owner=owner,
        allow_legacy=allow_legacy,
        source_id=source_id,
    )
    if q_filter is not None:
        body["filter"] = q_filter
    try:
        with _sync_http_client(base, timeout=15.0) as client:
            resp = client.post(
                f"{base}/collections/{col}/points/search",
                json=body,
                headers=headers,
            )
            if resp.status_code == 404:
                return []
            if resp.status_code >= 400:
                return None
            payload = resp.json()
    except (httpx.HTTPError, ValueError):
        return None
    results = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return None
    out: list[tuple[float, dict[str, Any]]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        pl = item.get("payload")
        if not isinstance(pl, dict):
            continue
        if "source_id" not in pl or "chunk_idx" not in pl:
            continue
        out.append((float(item.get("score") or 0.0), pl))
    return out


def _qdrant_delete(
    *,
    session_id: str = "",
    owner: str | None = None,
    allow_legacy: bool = False,
) -> bool:
    base = _qdrant_url()
    if not base:
        return False
    col = _qdrant_collection()
    headers = _qdrant_headers()
    q_filter = _qdrant_filter(
        session_id=session_id,
        owner=owner,
        allow_legacy=allow_legacy,
        exact_session=bool((session_id or "").strip()),
    )
    body: dict[str, Any] = {"filter": q_filter} if q_filter is not None else {"filter": {"must": []}}
    try:
        with _sync_http_client(base, timeout=15.0) as client:
            resp = client.post(
                f"{base}/collections/{col}/points/delete?wait=true",
                json=body,
                headers=headers,
            )
            return resp.status_code < 400
    except (httpx.HTTPError, ValueError):
        return False


def index_text(
    text: str,
    label: str = "tool_output",
    session_id: str = "",
    owner: str = "",
    context_bytes: int | None = None,
    embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
) -> dict[str, Any]:
    raw_bytes = len((text or "").encode("utf-8", errors="replace"))
    eff_ctx_bytes = raw_bytes if context_bytes is None else max(0, int(context_bytes))
    chunks = chunk_text_with_meta(text)
    sid = "ctx_" + uuid.uuid4().hex[:10]
    now = time.time()
    clean_label = (label or "source").strip()[:120]
    emb_res = _embed_texts([ch["body"] for ch in chunks], embed_fn=embed_fn)
    with closing(_con()) as con:
        try:
            con.execute(
                "insert into ctx_sources(id, session_id, owner, label, raw_bytes, context_bytes, chunk_count, created) "
                "values(?,?,?,?,?,?,?,?)",
                (sid, session_id or "", owner or "", clean_label, raw_bytes, eff_ctx_bytes, len(chunks), now),
            )
            con.executemany(
                "insert into ctx_fts(source_id, chunk_idx, session_id, owner, label, body) values(?,?,?,?,?,?)",
                [(sid, idx, session_id or "", owner or "", clean_label, ch["body"]) for idx, ch in enumerate(chunks)],
            )
            con.executemany(
                "insert into ctx_chunk_meta(source_id, chunk_idx, line_start, line_end, page) values(?,?,?,?,?)",
                [(sid, idx, int(ch["line_start"]), int(ch["line_end"]), ch["page"]) for idx, ch in enumerate(chunks)],
            )
            if emb_res is not None:
                model_name, vecs = emb_res
                con.executemany(
                    "insert into ctx_chunk_vec(source_id, chunk_idx, owner, session_id, model, dim, vec_json, vec_blob) "
                    "values(?,?,?,?,?,?,?,?)",
                    [
                        (sid, idx, owner or "", session_id or "", model_name, len(vec), "", _encode_vec_blob(vec))
                        for idx, vec in enumerate(vecs)
                        if vec
                    ],
                )
            con.commit()
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    qdrant_upserted = False
    if emb_res is not None and _qdrant_url():
        try:
            qdrant_upserted = _qdrant_upsert(sid, session_id or "", owner or "", clean_label, chunks, emb_res[1])
        except BaseException:
            with closing(_con()) as cleanup_con:
                try:
                    cleanup_con.execute("DELETE FROM ctx_chunk_vec WHERE source_id=?", (sid,))
                    cleanup_con.execute("DELETE FROM ctx_chunk_meta WHERE source_id=?", (sid,))
                    cleanup_con.execute("DELETE FROM ctx_fts WHERE source_id=?", (sid,))
                    cleanup_con.execute("DELETE FROM ctx_sources WHERE id=?", (sid,))
                    cleanup_con.commit()
                except BaseException:
                    if cleanup_con.in_transaction:
                        cleanup_con.rollback()
            raise
    return {
        "ok": True,
        "source_id": sid,
        "label": clean_label,
        "raw_bytes": raw_bytes,
        "context_bytes": eff_ctx_bytes,
        "chunks": len(chunks),
        "embedded": emb_res is not None,
        "qdrant_upserted": qdrant_upserted,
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


def _load_meta_map(con: sqlite3.Connection, rows: list[sqlite3.Row]) -> dict[tuple[str, int], dict[str, Any]]:
    pairs = [(str(r["source_id"]), int(r["chunk_idx"])) for r in rows]
    if not pairs:
        return {}
    sids = sorted({sid for sid, _ in pairs})
    placeholders = ",".join("?" for _ in sids)
    out: dict[tuple[str, int], dict[str, Any]] = {}
    try:
        meta_rows = con.execute(
            f"SELECT source_id, chunk_idx, line_start, line_end, page FROM ctx_chunk_meta WHERE source_id IN ({placeholders})",
            sids,
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    for mr in meta_rows:
        out[(str(mr["source_id"]), int(mr["chunk_idx"]))] = {
            "line_start": int(mr["line_start"]),
            "line_end": int(mr["line_end"]),
            "page": int(mr["page"]) if mr["page"] is not None else None,
        }
    return out


def _format_citation(label: str, meta: dict[str, Any] | None) -> str:
    if not meta:
        return label
    ls = meta.get("line_start")
    le = meta.get("line_end")
    pg = meta.get("page")
    if pg is not None and ls is not None and le is not None:
        return f"{label}:p.{pg}:L{ls}-L{le}"
    if ls is not None and le is not None:
        return f"{label}:L{ls}-L{le}"
    return label


def search(
    query: str,
    session_id: str = "",
    owner: str | None = None,
    allow_legacy: bool = False,
    source_id: str = "",
    limit: int = 5,
    embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
    rerank_fn: Callable[[str, list[dict[str, Any]]], list[float]] | None = None,
) -> dict[str, Any]:
    lim = max(1, min(int(limit), 12))
    pool_lim = max(lim * 3, 15)
    filter_sql, fargs = _scope_sql(session_id=session_id, owner=owner, allow_legacy=allow_legacy, source_id=source_id)
    tokens = _TOKEN_RE.findall((query or "").strip())

    with closing(_con()) as con:
        if not tokens:
            rows = con.execute(
                f"SELECT source_id, chunk_idx, label, body FROM ctx_fts WHERE {filter_sql} "
                "ORDER BY chunk_idx ASC LIMIT ?",
                [*fargs, lim],
            ).fetchall()
            meta_map = _load_meta_map(con, rows)
            hits = []
            for r in rows:
                sid = str(r["source_id"])
                cidx = int(r["chunk_idx"])
                meta = meta_map.get((sid, cidx))
                hits.append({
                    "source_id": sid,
                    "chunk": cidx,
                    "label": r["label"],
                    "line_start": meta["line_start"] if meta else None,
                    "line_end": meta["line_end"] if meta else None,
                    "page": meta["page"] if meta else None,
                    "citation": _format_citation(str(r["label"]), meta),
                    "snippet": str(r["body"])[:800],
                })
            return {"ok": True, "query": query, "hits": hits, "count": len(hits), "mode": "bm25", "reranked": False}

        rows = []
        if len(tokens) > 1:
            q_and = sanitize_fts_query(query, mode="and")
            if q_and:
                rows = con.execute(
                    f"SELECT source_id, chunk_idx, label, body, bm25(ctx_fts) AS rank "
                    f"FROM ctx_fts WHERE ctx_fts MATCH ? AND {filter_sql} ORDER BY rank LIMIT ?",
                    [q_and, *fargs, pool_lim],
                ).fetchall()
        if not rows:
            q_or = sanitize_fts_query(query, mode="or")
            if q_or:
                rows = con.execute(
                    f"SELECT source_id, chunk_idx, label, body, bm25(ctx_fts) AS rank "
                    f"FROM ctx_fts WHERE ctx_fts MATCH ? AND {filter_sql} ORDER BY rank LIMIT ?",
                    [q_or, *fargs, pool_lim],
                ).fetchall()

        vec_scored: list[tuple[float, Any]] = []
        mode = "bm25"
        vector_backend = "none"

        q_emb = _embed_texts([query], embed_fn=embed_fn) if (_qdrant_url() or embed_fn is not None or os.environ.get("MIYORI_EMBED_BASE", "").strip()) else None
        if q_emb is not None and q_emb[1] and q_emb[1][0] and _qdrant_url():
            q_hits = _qdrant_search(
                q_emb[1][0],
                session_id=session_id,
                owner=owner,
                allow_legacy=allow_legacy,
                source_id=source_id,
                limit=pool_lim,
            )
            if q_hits is not None:
                vector_backend = "qdrant"
                if q_hits:
                    cand_sids = sorted({str(pl.get("source_id") or "") for _, pl in q_hits if pl.get("source_id")})
                    if cand_sids:
                        ph = ",".join("?" for _ in cand_sids)
                        src_filter = filter_sql.replace("source_id=?", "id=?")
                        live_rows = con.execute(
                            f"SELECT id FROM ctx_sources WHERE id IN ({ph}) AND ({src_filter})",
                            [*cand_sids, *fargs],
                        ).fetchall()
                        live_sids = {str(r["id"]) for r in live_rows}
                        q_hits = [(sc, pl) for sc, pl in q_hits if str(pl.get("source_id") or "") in live_sids]
                if q_hits:
                    mode = "hybrid"
                    vec_scored = q_hits[:pool_lim]

        if vector_backend == "none" and q_emb is not None and q_emb[1] and q_emb[1][0]:
            q_vec = q_emb[1][0]
            vec_rows = con.execute(
                f"SELECT source_id, chunk_idx, vec_blob, vec_json "
                f"FROM ctx_chunk_vec WHERE {filter_sql} LIMIT 2000",
                fargs,
            ).fetchall()
            if vec_rows:
                scored_ids: list[tuple[float, str, int]] = []
                for vr in vec_rows:
                    c_vec = _decode_vec_row(vr["vec_blob"], vr["vec_json"])
                    if not c_vec:
                        continue
                    sim = _cosine(q_vec, c_vec)
                    scored_ids.append((sim, str(vr["source_id"]), int(vr["chunk_idx"])))
                scored_ids.sort(key=lambda x: x[0], reverse=True)
                top_scored = scored_ids[:pool_lim]
                if top_scored:
                    bm25_text = {
                        (str(r["source_id"]), int(r["chunk_idx"])): (str(r["label"]), str(r["body"]))
                        for r in rows
                    }
                    missing_pairs = [(sid, cidx) for _, sid, cidx in top_scored if (sid, cidx) not in bm25_text]
                    if missing_pairs:
                        miss_sids = sorted({sid for sid, _ in missing_pairs})
                        miss_set = set(missing_pairs)
                        ph = ",".join("?" for _ in miss_sids)
                        fts_rows = con.execute(
                            f"SELECT source_id, chunk_idx, label, body FROM ctx_fts "
                            f"WHERE source_id IN ({ph}) AND {filter_sql}",
                            [*miss_sids, *fargs],
                        ).fetchall()
                        for fr in fts_rows:
                            k = (str(fr["source_id"]), int(fr["chunk_idx"]))
                            if k in miss_set:
                                bm25_text[k] = (str(fr["label"]), str(fr["body"]))
                    for sim, sid, cidx in top_scored:
                        tb = bm25_text.get((sid, cidx))
                        if tb is not None:
                            vec_scored.append((sim, {
                                "source_id": sid,
                                "chunk_idx": cidx,
                                "label": tb[0],
                                "body": tb[1],
                            }))
                    if vec_scored:
                        mode = "hybrid"
                        vector_backend = "sqlite"

        if mode == "hybrid" and vec_scored:
            rrf_scores: dict[tuple[str, int], float] = {}
            payloads: dict[tuple[str, int], dict[str, Any]] = {}
            for rank_idx, r in enumerate(rows):
                key = (str(r["source_id"]), int(r["chunk_idx"]))
                rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (60.0 + rank_idx + 1.0)
                payloads[key] = {
                    "source_id": key[0],
                    "chunk": key[1],
                    "label": str(r["label"]),
                    "body": str(r["body"]),
                    "bm25": round(-float(r["rank"]), 4),
                }
            for rank_idx, (sim, vr) in enumerate(vec_scored):
                key = (str(vr["source_id"]), int(vr["chunk_idx"]))
                rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (60.0 + rank_idx + 1.0)
                entry = payloads.setdefault(key, {
                    "source_id": key[0],
                    "chunk": key[1],
                    "label": str(vr["label"]),
                    "body": str(vr["body"]),
                })
                entry["vector_score"] = round(float(sim), 4)

            ordered_keys = sorted(rrf_scores.keys(), key=lambda k: rrf_scores[k], reverse=True)[:pool_lim]
            all_meta_rows = list(rows) + [vr for _, vr in vec_scored]
            meta_map = _load_meta_map(con, all_meta_rows)
            hits = []
            for key in ordered_keys:
                p = payloads[key]
                meta = meta_map.get(key)
                hit: dict[str, Any] = {
                    "source_id": p["source_id"],
                    "chunk": p["chunk"],
                    "label": p["label"],
                    "line_start": meta["line_start"] if meta else None,
                    "line_end": meta["line_end"] if meta else None,
                    "page": meta["page"] if meta else None,
                    "citation": _format_citation(p["label"], meta),
                    "score": round(rrf_scores[key], 6),
                    "snippet": p["body"][:800],
                }
                if "vector_score" in p:
                    hit["vector_score"] = p["vector_score"]
                hits.append(hit)
        else:
            meta_map = _load_meta_map(con, rows)
            hits = []
            for r in rows:
                sid = str(r["source_id"])
                cidx = int(r["chunk_idx"])
                meta = meta_map.get((sid, cidx))
                hits.append({
                    "source_id": sid,
                    "chunk": cidx,
                    "label": r["label"],
                    "line_start": meta["line_start"] if meta else None,
                    "line_end": meta["line_end"] if meta else None,
                    "page": meta["page"] if meta else None,
                    "citation": _format_citation(str(r["label"]), meta),
                    "score": round(-float(r["rank"]), 4),
                    "snippet": str(r["body"])[:800],
                })

    hits, reranked = _rerank_hits(query, hits, rerank_fn=rerank_fn)
    hits = hits[:lim]
    return {
        "ok": True,
        "query": query,
        "hits": hits,
        "count": len(hits),
        "mode": mode,
        "vector_backend": vector_backend,
        "reranked": reranked,
    }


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
        "qdrant_configured": bool(_qdrant_url()),
        "embed_configured": bool(os.environ.get("MIYORI_EMBED_BASE", "").strip()),
        "rerank_configured": bool(os.environ.get("MIYORI_RERANK_BASE", "").strip()),
    }


def _purge_scope_sql(
    session_id: str = "",
    owner: str | None = None,
    allow_legacy: bool = False,
) -> tuple[str, list[Any]]:
    wheres: list[str] = []
    args: list[Any] = []
    clean_sid = (session_id or "").strip()
    if clean_sid:
        wheres.append("session_id=?")
        args.append(clean_sid)
    if owner is not None:
        if allow_legacy:
            wheres.append("(owner=? OR owner='')")
            args.append(owner)
        else:
            wheres.append("owner=?")
            args.append(owner)
    return (" AND ".join(wheres)) if wheres else "1=1", args


def purge(
    owner: str | None = None,
    session_id: str = "",
    allow_legacy: bool = False,
) -> int:
    filter_sql, args = _purge_scope_sql(session_id=session_id, owner=owner, allow_legacy=allow_legacy)
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            src_filter = filter_sql.replace("source_id=?", "id=?")
            con.execute(
                f"DELETE FROM ctx_chunk_vec WHERE source_id IN (SELECT id FROM ctx_sources WHERE {src_filter})",
                args,
            )
            con.execute(
                f"DELETE FROM ctx_chunk_meta WHERE source_id IN (SELECT id FROM ctx_sources WHERE {src_filter})",
                args,
            )
            cur = con.execute(f"DELETE FROM ctx_sources WHERE {src_filter}", args)
            con.execute(f"DELETE FROM ctx_fts WHERE {filter_sql}", args)
            con.commit()
            deleted = max(0, int(cur.rowcount or 0))
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    if _qdrant_url():
        _qdrant_delete(session_id=session_id, owner=owner, allow_legacy=allow_legacy)
    return deleted


def purge_sessions(
    session_ids: Iterable[str],
    owner: str | None = None,
    allow_legacy: bool = False,
) -> int:
    """Purge Context Vault entries for specific non-empty session_ids only (never touches account-wide session_id='')."""
    clean_sids = list(dict.fromkeys(str(s).strip() for s in session_ids if str(s or "").strip()))
    if not clean_sids:
        return 0
    owner_clause = ""
    owner_args: list[Any] = []
    if owner is not None:
        if allow_legacy:
            owner_clause = " AND (owner=? OR owner='')"
            owner_args = [owner]
        else:
            owner_clause = " AND owner=?"
            owner_args = [owner]
    deleted = 0
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            for offset in range(0, len(clean_sids), 400):
                batch = clean_sids[offset:offset + 400]
                ph = ",".join("?" for _ in batch)
                filter_sql = f"session_id IN ({ph}){owner_clause}"
                args = [*batch, *owner_args]
                con.execute(
                    f"DELETE FROM ctx_chunk_vec WHERE source_id IN (SELECT id FROM ctx_sources WHERE {filter_sql})",
                    args,
                )
                con.execute(
                    f"DELETE FROM ctx_chunk_meta WHERE source_id IN (SELECT id FROM ctx_sources WHERE {filter_sql})",
                    args,
                )
                cur = con.execute(f"DELETE FROM ctx_sources WHERE {filter_sql}", args)
                con.execute(f"DELETE FROM ctx_fts WHERE {filter_sql}", args)
                deleted += max(0, int(cur.rowcount or 0))
            con.commit()
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    if _qdrant_url():
        for sid in clean_sids:
            _qdrant_delete(session_id=sid, owner=owner, allow_legacy=allow_legacy)
    return deleted


def backfill_qdrant(
    batch_size: int = 64,
    embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
) -> dict[str, Any]:
    """Embed and upsert all existing SQLite ctx_sources/ctx_fts chunks into Qdrant."""
    if not _qdrant_url():
        return {"ok": False, "error": "MIYORI_QDRANT_URL is not configured"}

    bsz = max(1, min(int(batch_size or 64), 256))
    with closing(_con()) as con:
        sources = con.execute(
            "SELECT id, session_id, owner, label FROM ctx_sources ORDER BY created ASC"
        ).fetchall()
        n_sources = len(sources)
        n_chunks = 0
        n_upserted = 0
        for src in sources:
            sid = str(src["id"])
            rows = con.execute(
                "SELECT chunk_idx, body FROM ctx_fts WHERE source_id=? ORDER BY chunk_idx ASC",
                (sid,),
            ).fetchall()
            if not rows:
                continue
            n_chunks += len(rows)
            for off in range(0, len(rows), bsz):
                batch = rows[off : off + bsz]
                texts = [str(r["body"]) for r in batch]
                emb_res = _embed_texts(texts, embed_fn=embed_fn)
                if emb_res is None:
                    return {
                        "ok": False,
                        "error": "embedding backend unavailable (configure MIYORI_EMBED_BASE)",
                        "sources": n_sources,
                        "chunks_total": n_chunks,
                        "chunks_upserted": n_upserted,
                    }
                model_name, vecs = emb_res
                con.executemany(
                    "INSERT OR REPLACE INTO ctx_chunk_vec(source_id, chunk_idx, owner, session_id, model, dim, vec_json, vec_blob) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    [
                        (sid, int(r["chunk_idx"]), str(src["owner"] or ""), str(src["session_id"] or ""), model_name, len(vec), "", _encode_vec_blob(vec))
                        for r, vec in zip(batch, vecs)
                        if vec
                    ],
                )
                con.commit()
                chunks_payload = [{"body": str(r["body"])} for r in batch]
                # Preserve exact chunk_idx for Qdrant point IDs & payload
                base = _qdrant_url()
                first_dim = next((len(v) for v in vecs if v), 0)
                if base and first_dim > 0:
                    col = _qdrant_collection()
                    headers = _qdrant_headers()
                    points = [
                        {
                            "id": _qdrant_point_id(sid, int(r["chunk_idx"])),
                            "vector": vec,
                            "payload": {
                                "source_id": sid,
                                "chunk_idx": int(r["chunk_idx"]),
                                "session_id": str(src["session_id"] or ""),
                                "owner": str(src["owner"] or ""),
                                "label": str(src["label"] or ""),
                                "body": str(r["body"]),
                            },
                        }
                        for r, vec in zip(batch, vecs)
                        if vec
                    ]
                    if points:
                        with _sync_http_client(base, timeout=30.0) as client:
                            if not _qdrant_ensure_collection(client, base, col, first_dim, headers):
                                return {"ok": False, "error": "failed to ensure Qdrant collection"}
                            resp = client.put(
                                f"{base}/collections/{col}/points?wait=true",
                                json={"points": points},
                                headers=headers,
                            )
                            if resp.status_code >= 400:
                                return {"ok": False, "error": f"Qdrant HTTP {resp.status_code}"}
                        n_upserted += len(points)
    return {
        "ok": True,
        "sources": n_sources,
        "chunks_total": n_chunks,
        "chunks_upserted": n_upserted,
    }
