"""Session, project, and explicit memory store for the Miyori agent daemon."""
from __future__ import annotations

from contextlib import closing
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("MIYORI_ROOT", Path.home() / "miyori"))
DB = Path(os.environ.get("MIYORI_SESSIONS_DB", ROOT / "agent" / "sessions.sqlite"))


def _con() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE IF NOT EXISTS sessions(
        id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
        created REAL NOT NULL, updated REAL NOT NULL,
        project_id TEXT NOT NULL DEFAULT '', tone TEXT NOT NULL DEFAULT 'balanced')""")
    for col, ddl in (
        ("project_id", "TEXT NOT NULL DEFAULT ''"),
        ("tone", "TEXT NOT NULL DEFAULT 'balanced'"),
    ):
        try:
            con.execute(f"ALTER TABLE sessions ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass
    con.execute("""CREATE TABLE IF NOT EXISTS messages(
        id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL,
        content TEXT NOT NULL DEFAULT '', extra TEXT NOT NULL DEFAULT '{}',
        created REAL NOT NULL)""")
    con.execute("CREATE INDEX IF NOT EXISTS msg_session ON messages(session_id, id)")
    con.execute("""CREATE TABLE IF NOT EXISTS projects(
        id TEXT PRIMARY KEY, name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        instructions TEXT NOT NULL DEFAULT '',
        tone TEXT NOT NULL DEFAULT 'balanced',
        created REAL NOT NULL, updated REAL NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS memories(
        id TEXT PRIMARY KEY, scope TEXT NOT NULL DEFAULT 'global',
        content TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        created REAL NOT NULL, updated REAL NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS compaction_snapshots(
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL,
        mode TEXT NOT NULL,
        tier TEXT NOT NULL,
        before_tokens INTEGER NOT NULL,
        after_tokens INTEGER NOT NULL,
        summary TEXT NOT NULL DEFAULT '',
        archived_json TEXT NOT NULL DEFAULT '[]',
        created REAL NOT NULL)""")
    con.execute("CREATE INDEX IF NOT EXISTS cmp_session ON compaction_snapshots(session_id, created)")
    con.commit()
    return con


def new_session(model: str, title: str = "", project_id: str = "", tone: str = "balanced") -> str:
    sid = uuid.uuid4().hex[:16]
    now = time.time()
    with closing(_con()) as con:
        con.execute(
            "insert into sessions(id, title, model, created, updated, project_id, tone) values(?,?,?,?,?,?,?)",
            (sid, title, model, now, now, project_id or "", tone or "balanced"),
        )
        con.commit()
    return sid


def ensure_session(session_id: str, model: str, title: str = "",
                   project_id: str = "", tone: str = "balanced") -> str:
    now = time.time()
    with closing(_con()) as con:
        con.execute(
            "insert or ignore into sessions(id, title, model, created, updated, project_id, tone) values(?,?,?,?,?,?,?)",
            (session_id, title, model, now, now, project_id or "", tone or "balanced"),
        )
        con.commit()
    return session_id


def get_session(session_id: str) -> dict[str, Any] | None:
    with closing(_con()) as con:
        row = con.execute(
            "select id, title, model, created, updated, project_id, tone from sessions where id=?",
            (session_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"], "title": row["title"] or "(untitled)",
        "model": row["model"], "created": row["created"], "updated": row["updated"],
        "project_id": row["project_id"] or "", "tone": row["tone"] or "balanced",
    }


def update_session(session_id: str, title: str | None = None,
                   project_id: str | None = None, tone: str | None = None) -> dict[str, Any] | None:
    sets: list[str] = ["updated=?"]
    vals: list[Any] = [time.time()]
    if title is not None:
        sets.append("title=?")
        vals.append(title[:120])
    if project_id is not None:
        sets.append("project_id=?")
        vals.append(project_id)
    if tone is not None:
        sets.append("tone=?")
        vals.append(tone or "balanced")
    vals.append(session_id)
    with closing(_con()) as con:
        con.execute(f"update sessions set {', '.join(sets)} where id=?", vals)
        con.commit()
    return get_session(session_id)


def touch(session_id: str, title: str | None = None) -> None:
    with closing(_con()) as con:
        con.execute("update sessions set updated=? where id=?", (time.time(), session_id))
        if title:
            con.execute("update sessions set title=? where id=? and (title='' or title is null)",
                        (title[:120], session_id))
        con.commit()


def append(session_id: str, role: str, content: str, extra: dict | None = None) -> None:
    with closing(_con()) as con:
        con.execute("insert into messages(session_id, role, content, extra, created) values(?,?,?,?,?)",
                    (session_id, role, content, json.dumps(extra or {}, ensure_ascii=False), time.time()))
        con.commit()


def history(session_id: str, limit: int = 40) -> list[dict]:
    with closing(_con()) as con:
        rows = con.execute("select role, content, extra from messages where session_id=? "
                           "order by id desc limit ?", (session_id, limit)).fetchall()
    out: list[dict] = []
    for row in reversed(rows):
        extra = json.loads(row["extra"] or "{}")
        msg = {"role": row["role"], "content": row["content"]}
        if extra.get("tool_calls"):
            msg["tool_calls"] = extra["tool_calls"]
        if extra.get("tool_call_id"):
            msg["tool_call_id"] = extra["tool_call_id"]
        if extra.get("name"):
            msg["name"] = extra["name"]
        out.append(msg)
    return out


def sessions(limit: int = 50, project_id: str | None = None) -> list[dict]:
    with closing(_con()) as con:
        if project_id is not None:
            rows = con.execute(
                "select id, title, model, created, updated, project_id, tone from sessions "
                "where project_id=? order by updated desc limit ?",
                (project_id, limit),
            ).fetchall()
        else:
            rows = con.execute(
                "select id, title, model, created, updated, project_id, tone from sessions "
                "order by updated desc limit ?",
                (limit,),
            ).fetchall()
    return [{
        "id": r["id"], "title": r["title"] or "(untitled)", "model": r["model"],
        "updated": r["updated"], "project_id": r["project_id"] or "",
        "tone": r["tone"] or "balanced",
    } for r in rows]


def messages(session_id: str, limit: int = 200) -> list[dict]:
    with closing(_con()) as con:
        rows = con.execute("select role, content, extra, created from messages where session_id=? "
                           "order by id limit ?", (session_id, limit)).fetchall()
    return [{"role": r["role"], "content": r["content"], "extra": json.loads(r["extra"] or "{}"),
             "created": r["created"]} for r in rows]


def replace_with_summary(session_id: str, summary_text: str, keep_tail: int = 4,
                         extra_meta: dict[str, Any] | None = None) -> dict[str, int]:
    """Explicit /compact checkpoint: replace older messages cleanly without splitting tool pairs."""
    with closing(_con()) as con:
        rows = con.execute(
            "select id, role, content, extra, created from messages where session_id=? order by id asc",
            (session_id,),
        ).fetchall()
        if len(rows) <= keep_tail + 1:
            return {"before": len(rows), "after": len(rows)}
        split = max(0, len(rows) - max(0, keep_tail))
        while split > 0 and rows[split]["role"] == "tool":
            split -= 1
        if split <= 1:
            return {"before": len(rows), "after": len(rows)}
        tail = rows[split:]
        con.execute("delete from messages where session_id=?", (session_id,))
        now = time.time()
        meta = {"compacted": True, **(extra_meta or {})}
        con.execute(
            "insert into messages(session_id, role, content, extra, created) values(?,?,?,?,?)",
            (session_id, "assistant", summary_text, json.dumps(meta, ensure_ascii=False), now),
        )
        for r in tail:
            con.execute(
                "insert into messages(session_id, role, content, extra, created) values(?,?,?,?,?)",
                (session_id, r["role"], r["content"], r["extra"], r["created"]),
            )
        con.execute("update sessions set updated=? where id=?", (now, session_id))
        con.commit()
        after = len(tail) + 1
    return {"before": len(rows), "after": after}


def save_compaction_snapshot(session_id: str, mode: str, tier: str,
                             before_tokens: int, after_tokens: int,
                             summary: str, archived_messages: list[dict[str, Any]]) -> str:
    """Persist pre-compaction turns so history compression stays auditable and recoverable."""
    cid = "cmp_" + uuid.uuid4().hex[:10]
    now = time.time()
    with closing(_con()) as con:
        con.execute(
            "insert into compaction_snapshots(id, session_id, mode, tier, before_tokens, after_tokens, summary, archived_json, created) "
            "values(?,?,?,?,?,?,?,?,?)",
            (
                cid, session_id, mode, tier, int(before_tokens), int(after_tokens),
                summary, json.dumps(archived_messages, ensure_ascii=False), now,
            ),
        )
        con.commit()
    return cid


def list_compactions(session_id: str, limit: int = 20) -> list[dict[str, Any]]:
    with closing(_con()) as con:
        rows = con.execute(
            "select id, session_id, mode, tier, before_tokens, after_tokens, summary, created "
            "from compaction_snapshots where session_id=? order by created desc limit ?",
            (session_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def drop(session_id: str) -> None:
    with closing(_con()) as con:
        con.execute("delete from messages where session_id=?", (session_id,))
        con.execute("delete from sessions where id=?", (session_id,))
        con.commit()


# ---------------------------------------------------------------- projects

def list_projects() -> list[dict[str, Any]]:
    with closing(_con()) as con:
        rows = con.execute(
            "select id, name, description, instructions, tone, created, updated "
            "from projects order by updated desc"
        ).fetchall()
    return [dict(r) for r in rows]


def get_project(project_id: str) -> dict[str, Any] | None:
    if not project_id:
        return None
    with closing(_con()) as con:
        row = con.execute(
            "select id, name, description, instructions, tone, created, updated from projects where id=?",
            (project_id,),
        ).fetchone()
    return dict(row) if row else None


def create_project(name: str, description: str = "", instructions: str = "",
                   tone: str = "balanced") -> dict[str, Any]:
    pid = "proj_" + uuid.uuid4().hex[:10]
    now = time.time()
    with closing(_con()) as con:
        con.execute(
            "insert into projects(id, name, description, instructions, tone, created, updated) values(?,?,?,?,?,?,?)",
            (pid, name.strip()[:120] or "Untitled Project", description.strip(), instructions.strip(), tone or "balanced", now, now),
        )
        con.commit()
    return get_project(pid) or {"id": pid}


def update_project(project_id: str, name: str | None = None, description: str | None = None,
                   instructions: str | None = None, tone: str | None = None) -> dict[str, Any] | None:
    if not get_project(project_id):
        return None
    sets: list[str] = ["updated=?"]
    vals: list[Any] = [time.time()]
    if name is not None:
        sets.append("name=?")
        vals.append(name.strip()[:120] or "Untitled Project")
    if description is not None:
        sets.append("description=?")
        vals.append(description.strip())
    if instructions is not None:
        sets.append("instructions=?")
        vals.append(instructions.strip())
    if tone is not None:
        sets.append("tone=?")
        vals.append(tone or "balanced")
    vals.append(project_id)
    with closing(_con()) as con:
        con.execute(f"update projects set {', '.join(sets)} where id=?", vals)
        con.commit()
    return get_project(project_id)


def delete_project(project_id: str) -> bool:
    with closing(_con()) as con:
        con.execute("update sessions set project_id='' where project_id=?", (project_id,))
        cur = con.execute("delete from projects where id=?", (project_id,))
        con.commit()
        deleted = cur.rowcount > 0
    return deleted


# ---------------------------------------------------------------- explicit memory

def list_memories(scope: str | None = None) -> list[dict[str, Any]]:
    with closing(_con()) as con:
        if scope is not None:
            rows = con.execute(
                "select id, scope, content, enabled, created, updated from memories where scope=? order by updated desc",
                (scope,),
            ).fetchall()
        else:
            rows = con.execute(
                "select id, scope, content, enabled, created, updated from memories order by updated desc"
            ).fetchall()
    return [{**dict(r), "enabled": bool(r["enabled"])} for r in rows]


def active_memories(project_id: str = "") -> list[dict[str, Any]]:
    scopes = ["global"]
    if project_id:
        scopes.append(project_id)
    with closing(_con()) as con:
        q = f"select id, scope, content, enabled, created, updated from memories where enabled=1 and scope in ({','.join('?' for _ in scopes)}) order by updated desc limit 40"
        rows = con.execute(q, scopes).fetchall()
    return [{**dict(r), "enabled": True} for r in rows]


def add_memory(content: str, scope: str = "global") -> dict[str, Any]:
    mid = "mem_" + uuid.uuid4().hex[:10]
    now = time.time()
    with closing(_con()) as con:
        con.execute(
            "insert into memories(id, scope, content, enabled, created, updated) values(?,?,?,?,?,?)",
            (mid, (scope or "global").strip() or "global", content.strip()[:2000], 1, now, now),
        )
        con.commit()
        row = con.execute(
            "select id, scope, content, enabled, created, updated from memories where id=?",
            (mid,),
        ).fetchone()
    return {**dict(row), "enabled": bool(row["enabled"])}


def add_memory_if_new(content: str, scope: str = "global") -> dict[str, Any] | None:
    cleaned = content.strip()[:2000]
    if not cleaned:
        return None
    eff_scope = (scope or "global").strip() or "global"
    with closing(_con()) as con:
        existing = con.execute(
            "select 1 from memories where scope=? and lower(trim(content))=lower(trim(?)) limit 1",
            (eff_scope, cleaned),
        ).fetchone()
    if existing:
        return None
    return add_memory(cleaned, scope=eff_scope)


def update_memory(memory_id: str, content: str | None = None,
                  enabled: bool | None = None, scope: str | None = None) -> dict[str, Any] | None:
    sets: list[str] = ["updated=?"]
    vals: list[Any] = [time.time()]
    if content is not None:
        sets.append("content=?")
        vals.append(content.strip()[:2000])
    if enabled is not None:
        sets.append("enabled=?")
        vals.append(1 if enabled else 0)
    if scope is not None:
        sets.append("scope=?")
        vals.append(scope.strip() or "global")
    vals.append(memory_id)
    with closing(_con()) as con:
        existing = con.execute("select id from memories where id=?", (memory_id,)).fetchone()
        if not existing:
            return None
        con.execute(f"update memories set {', '.join(sets)} where id=?", vals)
        con.commit()
        row = con.execute(
            "select id, scope, content, enabled, created, updated from memories where id=?",
            (memory_id,),
        ).fetchone()
    return {**dict(row), "enabled": bool(row["enabled"])}


def delete_memory(memory_id: str) -> bool:
    with closing(_con()) as con:
        cur = con.execute("delete from memories where id=?", (memory_id,))
        con.commit()
        ok = cur.rowcount > 0
    return ok
