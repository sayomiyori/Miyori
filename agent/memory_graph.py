"""SQLite Temporal Knowledge Graph for owner-isolated durable facts (Phase 7).

Supports bi-temporal validity (`valid_from`, `valid_to`), automatic superseding
of open `(owner, subject, predicate)` assertions, point-in-time `as_of` queries,
and full provenance citations without an external graph database (ADR-0011).
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any
import uuid

from . import store

_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()
_INITIALIZED_TOKENS: dict[str, Any] = {}


def _con() -> sqlite3.Connection | store._PooledConn:
    db_path = Path(store.DB)
    resolved = str(db_path.resolve())
    con = store._con()
    cur_tok = store.db_init_token(resolved)
    try:
        if resolved not in _INITIALIZED_DBS or _INITIALIZED_TOKENS.get(resolved) != cur_tok:
            with _INIT_LOCK:
                if resolved not in _INITIALIZED_DBS or _INITIALIZED_TOKENS.get(resolved) != cur_tok:
                    con.execute("""CREATE TABLE IF NOT EXISTS kg_entities(
                        id TEXT PRIMARY KEY,
                        owner TEXT NOT NULL DEFAULT '',
                        name TEXT NOT NULL,
                        name_cf TEXT NOT NULL DEFAULT '',
                        kind TEXT NOT NULL DEFAULT 'concept',
                        summary TEXT NOT NULL DEFAULT '',
                        first_seen REAL NOT NULL,
                        last_seen REAL NOT NULL,
                        UNIQUE(owner, name))""")
                    ent_cols = {r[1] for r in con.execute("PRAGMA table_info(kg_entities)").fetchall()}
                    if "name_cf" not in ent_cols:
                        con.execute("ALTER TABLE kg_entities ADD COLUMN name_cf TEXT NOT NULL DEFAULT ''")
                        con.execute("UPDATE kg_entities SET name_cf = CFOLD(name) WHERE name_cf = '' AND name != ''")
                    con.execute("CREATE INDEX IF NOT EXISTS kg_ent_owner_cf ON kg_entities(owner, name_cf)")

                    con.execute("""CREATE TABLE IF NOT EXISTS kg_facts(
                        id TEXT PRIMARY KEY,
                        owner TEXT NOT NULL DEFAULT '',
                        subject_id TEXT NOT NULL,
                        subject_name TEXT NOT NULL,
                        subject_cf TEXT NOT NULL DEFAULT '',
                        predicate TEXT NOT NULL,
                        predicate_cf TEXT NOT NULL DEFAULT '',
                        object_value TEXT NOT NULL,
                        citation TEXT NOT NULL DEFAULT '',
                        confidence REAL NOT NULL DEFAULT 1.0,
                        valid_from REAL NOT NULL,
                        valid_to REAL,
                        superseded_by TEXT NOT NULL DEFAULT '',
                        created REAL NOT NULL)""")
                    fact_cols = {r[1] for r in con.execute("PRAGMA table_info(kg_facts)").fetchall()}
                    added_fact_cf = False
                    if "subject_cf" not in fact_cols:
                        con.execute("ALTER TABLE kg_facts ADD COLUMN subject_cf TEXT NOT NULL DEFAULT ''")
                        added_fact_cf = True
                    if "predicate_cf" not in fact_cols:
                        con.execute("ALTER TABLE kg_facts ADD COLUMN predicate_cf TEXT NOT NULL DEFAULT ''")
                        added_fact_cf = True
                    if added_fact_cf:
                        con.execute(
                            "UPDATE kg_facts SET subject_cf = CFOLD(subject_name), predicate_cf = CFOLD(predicate) "
                            "WHERE (subject_cf = '' AND subject_name != '') OR (predicate_cf = '' AND predicate != '')"
                        )
                    con.execute("CREATE INDEX IF NOT EXISTS kg_facts_subj ON kg_facts(owner, subject_name, predicate)")
                    con.execute("CREATE INDEX IF NOT EXISTS kg_facts_time ON kg_facts(owner, valid_from, valid_to)")
                    con.execute("CREATE INDEX IF NOT EXISTS kg_facts_owner_cf ON kg_facts(owner, subject_cf, predicate_cf, valid_to)")
                    con.commit()
                    _INITIALIZED_DBS.add(resolved)
                    _INITIALIZED_TOKENS[resolved] = cur_tok
    except Exception:
        con.close()
        raise
    return con


def _owner_sql(owner: str | None, allow_legacy: bool) -> tuple[str, list[Any]]:
    if owner is None:
        return "1=1", []
    if allow_legacy:
        return "(owner=? OR owner='')", [owner]
    return "owner=?", [owner]


def _serialize_fact(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "owner": row["owner"],
        "subject_id": row["subject_id"],
        "subject": row["subject_name"],
        "predicate": row["predicate"],
        "object": row["object_value"],
        "citation": row["citation"],
        "confidence": float(row["confidence"]),
        "valid_from": float(row["valid_from"]),
        "valid_to": float(row["valid_to"]) if row["valid_to"] is not None else None,
        "superseded_by": row["superseded_by"],
        "created": float(row["created"]),
    }


def assert_fact(
    owner: str,
    subject: str,
    predicate: str,
    object_value: str,
    *,
    citation: str = "",
    valid_from: float | None = None,
    subject_kind: str = "concept",
    confidence: float = 1.0,
    supersede: bool = True,
) -> dict[str, Any]:
    clean_owner = (owner or "").strip()
    clean_subj = " ".join((subject or "").split())[:160]
    clean_pred = " ".join((predicate or "").split()).lower()[:120]
    clean_obj = str(object_value or "").strip()[:1000]
    clean_cit = str(citation or "").strip()[:300]
    clean_kind = " ".join((subject_kind or "concept").split()).lower()[:60] or "concept"
    if not clean_subj or not clean_pred or not clean_obj:
        raise ValueError("subject, predicate, and object_value are required")
    eff_conf = max(0.0, min(1.0, float(confidence)))
    now = time.time()
    eff_from = float(valid_from) if valid_from is not None else now
    fact_id = "kgf_" + uuid.uuid4().hex[:12]

    subj_cf = clean_subj.casefold()
    pred_cf = clean_pred.casefold()
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        ent = con.execute(
            "SELECT id FROM kg_entities WHERE owner=? AND name_cf=?",
            (clean_owner, subj_cf),
        ).fetchone()
        if ent is None:
            ent_id = "kge_" + uuid.uuid4().hex[:12]
            con.execute(
                "INSERT INTO kg_entities(id, owner, name, name_cf, kind, summary, first_seen, last_seen) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (ent_id, clean_owner, clean_subj, subj_cf, clean_kind, "", eff_from, eff_from),
            )
        else:
            ent_id = str(ent["id"])
            con.execute(
                "UPDATE kg_entities SET last_seen=MAX(last_seen, ?), kind=? WHERE id=?",
                (eff_from, clean_kind, ent_id),
            )

        superseded_count = 0
        if supersede:
            cur = con.execute(
                "UPDATE kg_facts SET valid_to=?, superseded_by=? "
                "WHERE owner=? AND subject_cf=? AND predicate_cf=? AND valid_to IS NULL",
                (eff_from, fact_id, clean_owner, subj_cf, pred_cf),
            )
            superseded_count = int(cur.rowcount or 0)

        con.execute(
            "INSERT INTO kg_facts(id, owner, subject_id, subject_name, subject_cf, predicate, predicate_cf, "
            "object_value, citation, confidence, valid_from, valid_to, superseded_by, created) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                fact_id,
                clean_owner,
                ent_id,
                clean_subj,
                subj_cf,
                clean_pred,
                pred_cf,
                clean_obj,
                clean_cit,
                eff_conf,
                eff_from,
                None,
                "",
                now,
            ),
        )
        con.commit()
        row = con.execute("SELECT * FROM kg_facts WHERE id=?", (fact_id,)).fetchone()

    assert row is not None
    res = _serialize_fact(row)
    res["ok"] = True
    res["superseded_count"] = superseded_count
    return res


def invalidate_fact(
    owner: str | None,
    fact_id: str,
    *,
    valid_to: float | None = None,
    allow_legacy: bool = False,
) -> bool:
    where_owner, oargs = _owner_sql(owner, allow_legacy)
    eff_to = float(valid_to) if valid_to is not None else time.time()
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        cur = con.execute(
            f"UPDATE kg_facts SET valid_to=? WHERE id=? AND {where_owner} AND valid_to IS NULL",
            [eff_to, fact_id, *oargs],
        )
        con.commit()
    return int(cur.rowcount or 0) > 0


def query_graph(
    owner: str | None,
    *,
    query: str = "",
    subject: str = "",
    predicate: str = "",
    as_of: float | None = None,
    include_history: bool = False,
    allow_legacy: bool = False,
    limit: int = 20,
) -> dict[str, Any]:
    where_owner, args = _owner_sql(owner, allow_legacy)
    wheres = [where_owner]

    clean_subj = " ".join((subject or "").split())
    if clean_subj:
        wheres.append("subject_cf = ?")
        args.append(clean_subj.casefold())

    clean_pred = " ".join((predicate or "").split())
    if clean_pred:
        wheres.append("predicate_cf = ?")
        args.append(clean_pred.casefold())

    clean_q = (query or "").strip().casefold()
    if clean_q:
        like = f"%{clean_q}%"
        wheres.append(
            "(subject_cf LIKE ? OR predicate_cf LIKE ? "
            "OR CFOLD(object_value) LIKE ? OR CFOLD(citation) LIKE ?)"
        )
        args.extend([like, like, like, like])

    if not include_history:
        if as_of is not None:
            t = float(as_of)
            wheres.append("valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)")
            args.extend([t, t])
        else:
            wheres.append("valid_to IS NULL")

    lim = max(1, min(100, int(limit or 20)))
    sql = f"SELECT * FROM kg_facts WHERE {' AND '.join(wheres)} ORDER BY valid_from DESC, created DESC LIMIT ?"
    args.append(lim)
    with closing(_con()) as con:
        rows = con.execute(sql, args).fetchall()
    facts = [_serialize_fact(r) for r in rows]
    return {"ok": True, "facts": facts, "count": len(facts)}


def graph_stats(owner: str | None, *, allow_legacy: bool = False) -> dict[str, Any]:
    where_owner, args = _owner_sql(owner, allow_legacy)
    with closing(_con()) as con:
        ent_cnt = con.execute(f"SELECT COUNT(*) FROM kg_entities WHERE {where_owner}", args).fetchone()[0]
        active_cnt = con.execute(
            f"SELECT COUNT(*) FROM kg_facts WHERE {where_owner} AND valid_to IS NULL", args
        ).fetchone()[0]
        hist_cnt = con.execute(
            f"SELECT COUNT(*) FROM kg_facts WHERE {where_owner} AND valid_to IS NOT NULL", args
        ).fetchone()[0]
    return {
        "ok": True,
        "entities": int(ent_cnt or 0),
        "active_facts": int(active_cnt or 0),
        "historical_facts": int(hist_cnt or 0),
    }
