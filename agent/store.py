"""Session, project, account, auth-token, and explicit memory store for the Miyori agent daemon."""
from __future__ import annotations

from contextlib import closing, suppress
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("MIYORI_ROOT", Path.home() / "miyori"))
DB = Path(os.environ.get("MIYORI_SESSIONS_DB", ROOT / "agent" / "sessions.sqlite"))

_VALID_USER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,46}[A-Za-z0-9]$")
_SCHEMA_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()
_DB_FILE_SIGS: dict[str, tuple[int, int]] = {}
_DB_SCHEMA_GENERATION: dict[str, int] = {}
_SQLITE_POOL_ENABLED = os.environ.get("MIYORI_SQLITE_POOL", "0" if os.name == "nt" else "1") not in ("0", "false", "no")
_TLS = threading.local()


def _db_file_sig(db_path: Path) -> tuple[int, int] | None:
    try:
        st = db_path.stat()
    except OSError:
        return None
    return (int(st.st_dev), int(st.st_ino))


def db_init_token(db_key: str) -> tuple[int, tuple[int, int] | None]:
    """Return a monotonic schema generation + file identity token for dependent modules."""
    with _SCHEMA_LOCK:
        return (_DB_SCHEMA_GENERATION.get(db_key, 0), _DB_FILE_SIGS.get(db_key))


class _PooledConn:
    """Delegate sqlite3.Connection wrapper whose .close() is a no-op for thread-local reuse."""

    __slots__ = ("_raw", "_on_evict")

    def __init__(self, raw: sqlite3.Connection, on_evict: Any = None):
        self._raw = raw
        self._on_evict = on_evict

    def _evict(self):
        with suppress(Exception):
            self._raw.close()
        if self._on_evict is not None:
            with suppress(Exception):
                self._on_evict(self._raw)

    def close(self):
        try:
            if self._raw.in_transaction:
                self._raw.rollback()
        except sqlite3.Error:
            self._evict()

    def __enter__(self):
        return self._raw.__enter__()

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any):
        return self._raw.__exit__(exc_type, exc_val, exc_tb)

    def __getattr__(self, name: str):
        return getattr(self._raw, name)


def _evict_tls_conn(raw: sqlite3.Connection):
    if getattr(_TLS, "con", None) is raw:
        _TLS.con = None
        _TLS.db_key = None
        _TLS.db_sig = None


def close_thread_connections():
    """Close any thread-local pooled SQLite connection held by the current thread."""
    prev = getattr(_TLS, "con", None)
    if prev is not None:
        with suppress(Exception):
            prev.close()
        _TLS.con = None
        _TLS.db_key = None
        _TLS.db_sig = None


def _apply_fast_pragmas(con: sqlite3.Connection) -> None:
    con.execute("PRAGMA busy_timeout=15000")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA cache_size=-64000")
    con.execute("PRAGMA temp_store=MEMORY")
    con.execute("PRAGMA journal_size_limit=67108864")


def _init_schema(con: sqlite3.Connection) -> None:
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE IF NOT EXISTS sessions(
        id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
        created REAL NOT NULL, updated REAL NOT NULL,
        project_id TEXT NOT NULL DEFAULT '', tone TEXT NOT NULL DEFAULT 'balanced',
        owner TEXT NOT NULL DEFAULT '')""")
    for col, ddl in (
        ("project_id", "TEXT NOT NULL DEFAULT ''"),
        ("tone", "TEXT NOT NULL DEFAULT 'balanced'"),
        ("owner", "TEXT NOT NULL DEFAULT ''"),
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
        kind TEXT NOT NULL DEFAULT 'local',
        workspace_path TEXT NOT NULL DEFAULT '',
        ssh_host TEXT NOT NULL DEFAULT '',
        owner TEXT NOT NULL DEFAULT '',
        created REAL NOT NULL, updated REAL NOT NULL)""")
    for col, ddl in (
        ("kind", "TEXT NOT NULL DEFAULT 'local'"),
        ("workspace_path", "TEXT NOT NULL DEFAULT ''"),
        ("ssh_host", "TEXT NOT NULL DEFAULT ''"),
        ("owner", "TEXT NOT NULL DEFAULT ''"),
    ):
        try:
            con.execute(f"ALTER TABLE projects ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass
    con.execute("""CREATE TABLE IF NOT EXISTS memories(
        id TEXT PRIMARY KEY, scope TEXT NOT NULL DEFAULT 'global',
        content TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        owner TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT 'general',
        created REAL NOT NULL, updated REAL NOT NULL)""")
    for col, ddl in (
        ("owner", "TEXT NOT NULL DEFAULT ''"),
        ("category", "TEXT NOT NULL DEFAULT 'general'"),
    ):
        try:
            con.execute(f"ALTER TABLE memories ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass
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
    con.execute("""CREATE TABLE IF NOT EXISTS session_state(
        session_id TEXT PRIMARY KEY,
        goal TEXT NOT NULL DEFAULT '',
        constraints_json TEXT NOT NULL DEFAULT '[]',
        completed_json TEXT NOT NULL DEFAULT '[]',
        next_steps_json TEXT NOT NULL DEFAULT '[]',
        touched_files_json TEXT NOT NULL DEFAULT '[]',
        compaction_count INTEGER NOT NULL DEFAULT 0,
        updated REAL NOT NULL,
        eis_checkpoint_summary TEXT NOT NULL DEFAULT '',
        eis_checkpoint_upto_id INTEGER NOT NULL DEFAULT 0)""")
    existing_state_cols = {
        r[1] for r in con.execute("PRAGMA table_info(session_state)").fetchall()
    }
    for col, ddl in (
        ("eis_checkpoint_summary", "TEXT NOT NULL DEFAULT ''"),
        ("eis_checkpoint_upto_id", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if col not in existing_state_cols:
            con.execute(f"ALTER TABLE session_state ADD COLUMN {col} {ddl}")
    con.execute("""CREATE TABLE IF NOT EXISTS users(
        username TEXT PRIMARY KEY,
        pass_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'member',
        display_name TEXT NOT NULL DEFAULT '',
        prefs_json TEXT NOT NULL DEFAULT '{}',
        created REAL NOT NULL,
        updated REAL NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS auth_sessions(
        token_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        created REAL NOT NULL,
        expires REAL NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS turns(
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL,
        owner TEXT NOT NULL DEFAULT '',
        model TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'working',
        steps INTEGER NOT NULL DEFAULT 0,
        error TEXT NOT NULL DEFAULT '',
        started REAL NOT NULL,
        updated REAL NOT NULL,
        finished REAL,
        trace_id TEXT NOT NULL DEFAULT '',
        ttft_ms REAL,
        decode_tok_s REAL,
        wall_ms REAL)""")
    existing_turn_cols = {
        r[1] for r in con.execute("PRAGMA table_info(turns)").fetchall()
    }
    for col, ddl in (
        ("trace_id", "TEXT NOT NULL DEFAULT ''"),
        ("ttft_ms", "REAL"),
        ("decode_tok_s", "REAL"),
        ("wall_ms", "REAL"),
    ):
        if col not in existing_turn_cols:
            con.execute(f"ALTER TABLE turns ADD COLUMN {col} {ddl}")
    con.execute("CREATE INDEX IF NOT EXISTS turns_session ON turns(session_id, started DESC)")
    con.execute("CREATE INDEX IF NOT EXISTS turns_status ON turns(status)")
    con.execute("CREATE INDEX IF NOT EXISTS sess_owner_upd ON sessions(owner, updated DESC)")
    con.execute("CREATE INDEX IF NOT EXISTS sess_project ON sessions(project_id, updated DESC)")
    con.execute("CREATE INDEX IF NOT EXISTS mem_owner_scope ON memories(owner, enabled, scope, updated DESC)")
    con.execute("CREATE INDEX IF NOT EXISTS proj_owner_upd ON projects(owner, updated DESC)")
    con.execute("CREATE INDEX IF NOT EXISTS turns_owner_started ON turns(owner, started DESC)")
    con.execute("CREATE INDEX IF NOT EXISTS turns_trace_id ON turns(trace_id)")
    con.execute("CREATE INDEX IF NOT EXISTS auth_sess_expires ON auth_sessions(expires)")
    con.execute("CREATE INDEX IF NOT EXISTS auth_sess_user ON auth_sessions(username)")
    con.commit()


def _ensure_private_db_file(db_path: Path) -> None:
    """Pre-create SQLite file with mode 0600 on POSIX to avoid a 0644 umask window."""
    if os.name == "nt":
        return
    if not db_path.exists():
        try:
            fd = os.open(str(db_path), os.O_CREAT | os.O_WRONLY, 0o600)
            os.close(fd)
        except OSError:
            pass


def _chmod_private_db(db_path: Path) -> None:
    """Restrict SQLite DB/WAL/SHM files to owner-only (0600) on POSIX hosts."""
    if os.name == "nt":
        return
    for cand in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
        if cand.exists():
            with suppress(OSError):
                os.chmod(cand, 0o600)


def _con() -> sqlite3.Connection | _PooledConn:
    DB.parent.mkdir(parents=True, exist_ok=True)
    db_key = str(DB.resolve())
    cur_sig = _db_file_sig(DB)
    if _SQLITE_POOL_ENABLED:
        pooled = getattr(_TLS, "con", None)
        if (
            pooled is not None
            and getattr(_TLS, "db_key", None) == db_key
            and cur_sig is not None
            and getattr(_TLS, "db_sig", None) == cur_sig
            and db_key in _INITIALIZED_DBS
            and _DB_FILE_SIGS.get(db_key) == cur_sig
        ):
            return _PooledConn(pooled, on_evict=_evict_tls_conn)
        if pooled is not None:
            close_thread_connections()

    need_init = (
        db_key not in _INITIALIZED_DBS
        or cur_sig is None
        or _DB_FILE_SIGS.get(db_key) != cur_sig
    )
    _ensure_private_db_file(DB)
    con = sqlite3.connect(DB, timeout=15)
    try:
        con.row_factory = sqlite3.Row
        con.create_function("CFOLD", 1, lambda s: str(s or "").casefold())
        _apply_fast_pragmas(con)
        if need_init:
            with _SCHEMA_LOCK:
                post_sig = _db_file_sig(DB)
                has_turns = con.execute(
                    "select 1 from sqlite_master where type='table' and name='turns'"
                ).fetchone()
                if (
                    has_turns is None
                    or db_key not in _INITIALIZED_DBS
                    or _DB_FILE_SIGS.get(db_key) != post_sig
                ):
                    _init_schema(con)
                    _INITIALIZED_DBS.add(db_key)
                    if post_sig is not None:
                        _DB_FILE_SIGS[db_key] = post_sig
                    _DB_SCHEMA_GENERATION[db_key] = _DB_SCHEMA_GENERATION.get(db_key, 0) + 1
                _chmod_private_db(DB)
        if _SQLITE_POOL_ENABLED:
            _TLS.con = con
            _TLS.db_key = db_key
            _TLS.db_sig = _db_file_sig(DB)
            return _PooledConn(con, on_evict=_evict_tls_conn)
        return con
    except Exception:
        con.close()
        raise


def _owner_clause(owner: str | None, allow_legacy: bool = False) -> tuple[str, list[Any]]:
    if owner is None:
        return "", []
    if allow_legacy:
        return "(owner=? OR owner='')", [owner]
    return "owner=?", [owner]


# ---------------------------------------------------------------- users & auth

def _hash_password(password: str, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 240_000)
    return f"pbkdf2_sha256$240000${salt.hex()}${dk.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    parts = (stored or "").split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iters = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return hmac.compare_digest(dk, expected)


def create_user(username: str, password: str, role: str = "member", display_name: str = "") -> dict[str, Any]:
    clean = (username or "").strip()
    if not _VALID_USER_RE.fullmatch(clean):
        raise ValueError("username must be 2-48 chars: A-Z a-z 0-9 _ . -")
    if len(password or "") < 6:
        raise ValueError("password must be at least 6 characters")
    eff_role = "admin" if role == "admin" else "member"
    now = time.time()
    ph = _hash_password(password)
    with closing(_con()) as con:
        exists = con.execute("select 1 from users where username=?", (clean,)).fetchone()
        if exists:
            raise ValueError(f"user '{clean}' already exists")
        con.execute(
            "insert into users(username, pass_hash, role, display_name, prefs_json, created, updated) values(?,?,?,?,?,?,?)",
            (clean, ph, eff_role, (display_name or clean).strip()[:80], "{}", now, now),
        )
        con.commit()
    return {"username": clean, "role": eff_role, "display_name": (display_name or clean).strip()[:80], "created": now}


def list_users() -> list[dict[str, Any]]:
    with closing(_con()) as con:
        rows = con.execute(
            "select username, role, display_name, created, updated from users order by created asc"
        ).fetchall()
    return [dict(r) for r in rows]


def update_user_password(username: str, new_password: str) -> bool:
    if len(new_password or "") < 6:
        raise ValueError("password must be at least 6 characters")
    ph = _hash_password(new_password)
    now = time.time()
    with closing(_con()) as con:
        cur = con.execute("update users set pass_hash=?, updated=? where username=?", (ph, now, username))
        if cur.rowcount > 0:
            con.execute("delete from auth_sessions where username=?", (username,))
        con.commit()
        return cur.rowcount > 0


def revoke_user_account(username: str) -> bool:
    """Atomically remove user credentials, sessions, and pairing codes to block new turns/pairings."""
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        cur = con.execute("delete from users where username=?", (username,))
        if cur.rowcount <= 0:
            con.rollback()
            return False
        con.execute("delete from auth_sessions where username=?", (username,))
        for opt_sql in (
            "delete from device_pairings where owner=?",
            "update devices set revoked=1, status='revoked' where owner=?",
        ):
            try:
                con.execute(opt_sql, (username,))
            except sqlite3.OperationalError:
                pass
        con.commit()
        return True


def purge_owner_data(username: str) -> None:
    """Purge sessions, messages, turns, memories, projects, KG, and workflows for a deleted user."""
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("delete from auth_sessions where username=?", (username,))
        con.execute("delete from memories where owner=?", (username,))
        con.execute("delete from projects where owner=?", (username,))
        sids = [r["id"] for r in con.execute("select id from sessions where owner=?", (username,)).fetchall()]
        if sids:
            ph = ",".join("?" for _ in sids)
            con.execute(f"delete from messages where session_id in ({ph})", sids)
            con.execute(f"delete from compaction_snapshots where session_id in ({ph})", sids)
            con.execute(f"delete from session_state where session_id in ({ph})", sids)
            con.execute(f"delete from turns where session_id in ({ph})", sids)
            con.execute(f"delete from sessions where id in ({ph})", sids)
        con.execute("delete from turns where owner=?", (username,))
        for opt_sql in (
            "delete from kg_facts where owner=?",
            "delete from kg_entities where owner=?",
            "delete from workflow_steps where workflow_id in (select id from workflows where owner=?)",
            "delete from workflows where owner=?",
        ):
            try:
                con.execute(opt_sql, (username,))
            except sqlite3.OperationalError:
                pass
        con.commit()


def delete_user(username: str) -> bool:
    if not revoke_user_account(username):
        return False
    purge_owner_data(username)
    return True


def get_user_prefs(username: str) -> dict[str, Any]:
    if not username:
        return {}
    with closing(_con()) as con:
        row = con.execute("select prefs_json from users where username=?", (username,)).fetchone()
    if not row:
        return {}
    try:
        parsed = json.loads(row["prefs_json"] or "{}")
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def set_user_prefs(username: str, prefs: dict[str, Any], role_hint: str = "member") -> dict[str, Any]:
    clean = prefs if isinstance(prefs, dict) else {}
    encoded = json.dumps(clean, ensure_ascii=False)[:65536]
    now = time.time()
    with closing(_con()) as con:
        row = con.execute("select username from users where username=?", (username,)).fetchone()
        if row:
            con.execute("update users set prefs_json=?, updated=? where username=?", (encoded, now, username))
        else:
            # Env bootstrap admin can still sync prefs across devices cleanly
            con.execute(
                "insert into users(username, pass_hash, role, display_name, prefs_json, created, updated) values(?,?,?,?,?,?,?)",
                (username, "", role_hint, username, encoded, now, now),
            )
        con.commit()
    return clean


def user_has_password_hash(username: str) -> bool:
    clean = (username or "").strip()
    if not clean:
        return False
    with closing(_con()) as con:
        row = con.execute("select pass_hash from users where username=?", (clean,)).fetchone()
    return bool(row and row["pass_hash"])


def verify_user_credentials(username: str, password: str,
                            admin_user: str = "", admin_pass: str = "") -> dict[str, Any] | None:
    clean = (username or "").strip()
    if not clean or not password:
        return None
    with closing(_con()) as con:
        row = con.execute(
            "select username, pass_hash, role, display_name, prefs_json from users where username=?",
            (clean,),
        ).fetchone()
    if row and row["pass_hash"]:
        if not _verify_password(password, row["pass_hash"]):
            return None
        try:
            prefs = json.loads(row["prefs_json"] or "{}")
        except ValueError:
            prefs = {}
        return {
            "username": row["username"],
            "role": "admin" if row["username"] == admin_user else (row["role"] or "member"),
            "display_name": row["display_name"] or row["username"],
            "prefs": prefs if isinstance(prefs, dict) else {},
        }
    if admin_user and admin_pass and hmac.compare_digest(clean.encode(), admin_user.encode()) and hmac.compare_digest(password.encode(), admin_pass.encode()):
        return {
            "username": admin_user,
            "role": "admin",
            "display_name": admin_user,
            "prefs": get_user_prefs(admin_user),
        }
    return None


def get_user_public(username: str, admin_user: str = "") -> dict[str, Any]:
    with closing(_con()) as con:
        row = con.execute(
            "select username, role, display_name, prefs_json from users where username=?",
            (username,),
        ).fetchone()
    if row:
        try:
            prefs = json.loads(row["prefs_json"] or "{}")
        except ValueError:
            prefs = {}
        return {
            "username": row["username"],
            "role": "admin" if row["username"] == admin_user else (row["role"] or "member"),
            "display_name": row["display_name"] or row["username"],
            "prefs": prefs if isinstance(prefs, dict) else {},
        }
    return {
        "username": username,
        "role": "admin" if username == admin_user else "member",
        "display_name": username,
        "prefs": {},
    }


def _token_digest(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue_auth_token(username: str, ttl_seconds: int = 30 * 86400) -> str:
    tok = secrets.token_urlsafe(32)
    now = time.time()
    exp = now + max(60, int(ttl_seconds))
    with closing(_con()) as con:
        con.execute("delete from auth_sessions where expires < ?", (now,))
        con.execute(
            "insert into auth_sessions(token_hash, username, created, expires) values(?,?,?,?)",
            (_token_digest(tok), username, now, exp),
        )
        con.commit()
    return tok


def resolve_auth_token(raw_token: str) -> str | None:
    if not raw_token:
        return None
    now = time.time()
    with closing(_con()) as con:
        row = con.execute(
            "select username, expires from auth_sessions where token_hash=?",
            (_token_digest(raw_token),),
        ).fetchone()
        if not row:
            return None
        if float(row["expires"]) < now:
            con.execute("delete from auth_sessions where token_hash=?", (_token_digest(raw_token),))
            con.commit()
            return None
        return str(row["username"])


def resolve_auth_user(
    raw_token: str,
    admin_user: str = "",
    *,
    include_prefs: bool = False,
) -> dict[str, Any] | None:
    """Resolve cookie auth token and public user record in a single SQLite query."""
    if not raw_token:
        return None
    now = time.time()
    digest = _token_digest(raw_token)
    cols = (
        "a.username, a.expires, u.username AS u_exists, u.role, u.display_name, u.prefs_json"
        if include_prefs
        else "a.username, a.expires, u.username AS u_exists, u.role, u.display_name"
    )
    with closing(_con()) as con:
        row = con.execute(
            f"select {cols} from auth_sessions a "
            "left join users u on u.username = a.username "
            "where a.token_hash=?",
            (digest,),
        ).fetchone()
        if not row:
            return None
        if float(row["expires"]) < now:
            con.execute("delete from auth_sessions where token_hash=?", (digest,))
            con.commit()
            return None
        uname = str(row["username"])
        has_user = row["u_exists"] is not None
        role = "admin" if uname == admin_user else ((row["role"] or "member") if has_user else "member")
        display_name = (row["display_name"] or uname) if has_user else uname
        prefs: dict[str, Any] = {}
        if include_prefs and has_user:
            try:
                parsed = json.loads(row["prefs_json"] or "{}")
                if isinstance(parsed, dict):
                    prefs = parsed
            except ValueError:
                prefs = {}
        return {
            "username": uname,
            "role": role,
            "display_name": display_name,
            "prefs": prefs,
        }


def revoke_auth_token(raw_token: str) -> None:
    if not raw_token:
        return
    with closing(_con()) as con:
        con.execute("delete from auth_sessions where token_hash=?", (_token_digest(raw_token),))
        con.commit()


# ---------------------------------------------------------------- sessions

def new_session(model: str, title: str = "", project_id: str = "", tone: str = "balanced", owner: str = "") -> str:
    sid = uuid.uuid4().hex[:16]
    now = time.time()
    with closing(_con()) as con:
        con.execute(
            "insert into sessions(id, title, model, created, updated, project_id, tone, owner) values(?,?,?,?,?,?,?,?)",
            (sid, title, model, now, now, project_id or "", tone or "balanced", owner or ""),
        )
        con.commit()
    return sid


def ensure_session(session_id: str, model: str, title: str = "",
                   project_id: str = "", tone: str = "balanced", owner: str = "",
                   allow_legacy: bool = False) -> str:
    now = time.time()
    eff_owner = owner or ""
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("select owner from sessions where id=?", (session_id,)).fetchone()
        if row is not None:
            existing_owner = str(row["owner"] or "")
            if existing_owner != eff_owner and not (allow_legacy and existing_owner == ""):
                con.rollback()
                raise PermissionError("session owned by another user")
        else:
            con.execute(
                "insert into sessions(id, title, model, created, updated, project_id, tone, owner) values(?,?,?,?,?,?,?,?)",
                (session_id, title, model, now, now, project_id or "", tone or "balanced", eff_owner),
            )
        con.commit()
    return session_id


def get_session(session_id: str, owner: str | None = None, allow_legacy: bool = False) -> dict[str, Any] | None:
    clause, params = _owner_clause(owner, allow_legacy)
    q = "select id, title, model, created, updated, project_id, tone, owner from sessions where id=?"
    args: list[Any] = [session_id]
    if clause:
        q += f" and {clause}"
        args.extend(params)
    with closing(_con()) as con:
        row = con.execute(q, args).fetchone()
    if not row:
        return None
    return {
        "id": row["id"], "title": row["title"] or "(untitled)",
        "model": row["model"], "created": row["created"], "updated": row["updated"],
        "project_id": row["project_id"] or "", "tone": row["tone"] or "balanced",
        "owner": row["owner"] or "",
    }


def update_session(session_id: str, title: str | None = None,
                   project_id: str | None = None, tone: str | None = None,
                   owner: str | None = None, allow_legacy: bool = False) -> dict[str, Any] | None:
    if not get_session(session_id, owner=owner, allow_legacy=allow_legacy):
        return None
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
    return get_session(session_id, owner=owner, allow_legacy=allow_legacy)


def touch(session_id: str, title: str | None = None) -> None:
    with closing(_con()) as con:
        con.execute("update sessions set updated=? where id=?", (time.time(), session_id))
        if title:
            con.execute("update sessions set title=? where id=? and (title='' or title is null)",
                        (title[:120], session_id))
        con.commit()


def _parse_extra(raw: Any):
    if isinstance(raw, dict):
        return raw
    if not raw or not isinstance(raw, (str, bytes, bytearray)):
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def append(session_id: str, role: str, content: str, extra: dict | None = None):
    with closing(_con()) as con:
        cur = con.execute(
            "insert into messages(session_id, role, content, extra, created) values(?,?,?,?,?)",
            (session_id, role, content, json.dumps(extra or {}, ensure_ascii=False), time.time()),
        )
        con.commit()
        return int(cur.lastrowid or 0)


def update_message_content(message_id: int, content: str):
    if not message_id or message_id <= 0:
        return
    with closing(_con()) as con:
        con.execute("update messages set content=? where id=?", (content, int(message_id)))
        con.commit()


def _eis_photo_notice(receipt: Any):
    """Render only known facts. Raw paths, names and instructions stay in messages()."""
    if isinstance(receipt, list):
        return "".join(_eis_photo_notice(item) for item in receipt)
    if not isinstance(receipt, dict):
        return ""
    action = receipt.get("action")
    confirmed = receipt.get("confirmed") is True
    description = {
        "delete_eis_media": "Удаление фото ЕИС",
        "remove_site_gallery": "Удаление фото MODX",
        "remove_bg_media": "Удаление фона фото ЕИС",
        "remove_bg_site": "Удаление фона фото MODX",
        "import_site_gallery": "Импорт галереи сайта в ЕИС",
        "attach_url": "Добавление фото по URL в ЕИС",
        "attach_page_gallery": "Добавление фото со страницы в ЕИС",
    }.get(action) if isinstance(action, str) else None
    if not description:
        return ""
    for key, label in (("media_id", " № "), ("product_id", " товара № "), ("site_index", ", позиция в старой галерее № ")):
        value = receipt.get(key)
        if type(value) is int and 0 <= value <= 2**63 - 1:
            description += f"{label}{value + 1 if key == 'site_index' else value}"
    if not confirmed:
        return f" Результат операции с фото не подтверждён. {description}. Состояние неизвестно."
    if action == "remove_site_gallery":
        description += ". Указанного снимка нет в оставшейся галерее. Исходная позиция неизвестна"
    new_id = receipt.get("new_id")
    if type(new_id) is int and 0 < new_id <= 2**63 - 1:
        description += f". Новое фото ЕИС № {new_id}"
    count = receipt.get("count")
    if action in {"import_site_gallery", "attach_page_gallery"} and type(count) is int and 0 <= count <= 2**63 - 1:
        description += f". Обработано фото: {count}"
    # Include the exact checked fields that established the historical fact.
    # Do not let arbitrary API text, other photos or tool arguments leak into context.
    proof: dict[str, Any] = {}
    mid = receipt.get("media_id")
    pid = receipt.get("product_id")
    if action == "delete_eis_media" and type(mid) is int and 0 < mid <= 2**63 - 1:
        proof["deleted_media_id"] = mid
    elif action in {"remove_bg_media", "remove_bg_site"} and type(new_id) is int and 0 < new_id <= 2**63 - 1:
        proof.update(bg_removed=True, id=new_id)
        if action == "remove_bg_media" and type(mid) is int and 0 < mid <= 2**63 - 1:
            proof["replaced_media_id"] = mid
    elif action == "attach_url" and type(new_id) is int and 0 < new_id <= 2**63 - 1:
        proof["id"] = new_id
        if type(pid) is int and 0 < pid <= 2**63 - 1:
            proof["product_id"] = pid
    elif action in {"import_site_gallery", "attach_page_gallery"}:
        if type(pid) is int and 0 < pid <= 2**63 - 1:
            proof["product_id"] = pid
        if type(count) is int and 0 <= count <= 2**63 - 1:
            proof["count"] = count
    notice = f" ЕИС подтвердила выполненную операцию с фото. {description}."
    if proof:
        data = json.dumps({"ok": True, **proof}, separators=(",", ":"))
        notice += f" Результат инструмента ЕИС {data}."
    return notice


def _get_eis_checkpoint_on_con(con: Any, session_id: str):
    row = con.execute(
        "select eis_checkpoint_summary, eis_checkpoint_upto_id from session_state where session_id=?",
        (session_id,),
    ).fetchone()
    if not row:
        return "", 0
    summary = str(row["eis_checkpoint_summary"] or "")
    upto_id = int(row["eis_checkpoint_upto_id"] or 0)
    if not summary or upto_id <= 0:
        return "", 0
    return summary, upto_id


def get_eis_compaction_checkpoint(session_id: str):
    with closing(_con()) as con:
        summary, upto_id = _get_eis_checkpoint_on_con(con, session_id)
    if not summary or upto_id <= 0:
        return None
    return {"summary": summary, "upto_message_id": upto_id}


def is_eis_session(session_id: str):
    """Return True if the session uses EIS transcript preservation (by checkpoint, turn tags, or owner prefs)."""
    with closing(_con()) as con:
        _, upto_id = _get_eis_checkpoint_on_con(con, session_id)
        if upto_id > 0:
            return True
        tagged = con.execute(
            "select extra from messages where session_id=? and extra like '%eis_turn_id%' limit 5",
            (session_id,),
        ).fetchall()
        for row in tagged:
            if isinstance(_parse_extra(row["extra"]).get("eis_turn_id"), str):
                return True
        srow = con.execute("select owner from sessions where id=?", (session_id,)).fetchone()
    if srow and srow["owner"]:
        prefs = get_user_prefs(str(srow["owner"]))
        if str(prefs.get("accountProfile") or "").strip().lower() == "eis":
            return True
    return False


def _load_history_entries(
    con: Any,
    session_id: str,
    eff_limit: int,
    *,
    eis_chat: bool = False,
    max_id: int | None = None,
):
    ckpt_summary, ckpt_upto_id = _get_eis_checkpoint_on_con(con, session_id) if eis_chat else ("", 0)
    wheres = ["session_id=?"]
    params: list[Any] = [session_id]
    if ckpt_summary and ckpt_upto_id > 0:
        wheres.append("id > ?")
        params.append(ckpt_upto_id)
    if max_id is not None and max_id > 0:
        wheres.append("id <= ?")
        params.append(int(max_id))
    params.append(eff_limit)
    rows = con.execute(
        f"select id, role, content, extra, created from messages where {' and '.join(wheres)} "
        "order by id desc limit ?",
        params,
    ).fetchall()
    entries = [(r, _parse_extra(r["extra"])) for r in reversed(rows)]
    # A cancelled request must not be interpreted as a second instruction on
    # the next turn. Use persisted IDs for every newly recorded message.
    ids = list({e["eis_turn_id"] for _, e in entries if isinstance(e.get("eis_turn_id"), str)})
    withdrawn: set[str] = set()
    for offset in range(0, len(ids), 500):
        batch = ids[offset:offset + 500]
        placeholders = ",".join("?" for _ in batch)
        withdrawn.update(r["id"] for r in con.execute(
            "select id from turns where session_id=? and status in ('cancelled', 'interrupted') "
            f"and id in ({placeholders})", [session_id, *batch],
        ))
    if eis_chat and entries and any(not e.get("eis_turn_id") for _, e in entries):
        # Old versions had no message-to-turn key. Never assign one in
        # SQLite. Treat unlinked blocks that started during a cancelled
        # interval as non-actionable in the model view only.
        windows = list(con.execute(
            "select started, finished from turns where session_id=? "
            "and status in ('cancelled', 'interrupted') and finished >= ? and started <= ?",
            (session_id, entries[0][0]["created"], entries[-1][0]["created"]),
        ))
        legacy = None
        for index, (row, extra) in enumerate(entries):
            if extra.get("eis_turn_id"):
                legacy = None
                continue
            if index == 0 or row["role"] == "user":
                legacy = None
                if any(w["started"] <= row["created"] <= w["finished"] for w in windows):
                    legacy = f"legacy:{index}"
                    withdrawn.add(legacy)
            if legacy is not None:
                extra["eis_turn_id"] = legacy

    raw_items: list[tuple[dict[str, Any], int | str, bool]] = []
    notices: dict[str, dict[str, Any]] = {}
    tid_max_id: dict[str, int] = {}
    for row, extra in entries:
        row_id = int(row["id"])
        tid = extra.get("eis_turn_id")
        if isinstance(tid, str) and tid in withdrawn:
            # Keep tool calls and responses together, including at a history limit.
            # Never reissue cancelled instructions or feed pending tool arguments back.
            prev_max = tid_max_id.get(tid, 0)
            if row_id > prev_max:
                tid_max_id[tid] = row_id
            if tid not in notices:
                raw_items.append(({"role": "user", "content": "[Запрос ЕИС остановлен.]"}, tid, False))
                notice = {"role": "assistant", "content": "Остановлено. Не продолжать это задание. Перед новым изменением проверить текущее состояние."}
                notices[tid] = notice
                raw_items.append((notice, tid, True))
            if row["role"] == "tool":
                notices[tid]["content"] += _eis_photo_notice(extra.get("eis_photo_result"))
            continue
        msg: dict[str, Any] = {"role": row["role"], "content": row["content"]}
        if extra.get("tool_calls"):
            msg["tool_calls"] = extra["tool_calls"]
        if extra.get("thinking_blocks"):
            msg["thinking_blocks"] = extra["thinking_blocks"]
        if extra.get("tool_call_id"):
            msg["tool_call_id"] = extra["tool_call_id"]
        if extra.get("name"):
            msg["name"] = extra["name"]
        raw_items.append((msg, row_id, False))

    resolved: list[tuple[dict[str, Any], int, bool]] = [
        (msg, tid_max_id[ref] if isinstance(ref, str) else ref, is_w_asst)
        for msg, ref, is_w_asst in raw_items
    ]
    while resolved and resolved[0][0].get("role") == "tool":
        resolved.pop(0)
    if ckpt_summary and ckpt_upto_id > 0:
        resolved.insert(0, ({"role": "assistant", "content": ckpt_summary}, ckpt_upto_id, False))
    return resolved, ckpt_upto_id


def history(session_id: str, limit: int | None = None, *, eis_chat: bool = False) -> list[dict]:
    """Model context. messages() retains the user's original transcript and tool receipts."""
    eff_limit = (
        max(1, int(limit))
        if limit is not None
        else max(20, int(os.environ.get("MIYORI_HISTORY_LIMIT", "200")))
    )
    with closing(_con()) as con:
        resolved, _ = _load_history_entries(con, session_id, eff_limit, eis_chat=eis_chat)
    return [msg for msg, _, _ in resolved]


def _align_split_to_user(roles: list[str], split: int, *, min_older: int = 2, blocked_mask: list[bool] | None = None) -> int:
    """Keep split off tool/blocked messages and prefer starting tail on a user turn."""
    n = len(roles)
    if split <= 0 or split >= n:
        return split
    def _blocked(idx: int) -> bool:
        return roles[idx] == "tool" or bool(blocked_mask and blocked_mask[idx])
    while split > 0 and _blocked(split):
        split -= 1
    if split < n and roles[split] == "assistant":
        back = split - 1
        while back >= min_older and (_blocked(back) or roles[back] != "user"):
            back -= 1
        if back >= min_older and not _blocked(back):
            return back
        fwd = split + 1
        while fwd < n and (_blocked(fwd) or roles[fwd] != "user"):
            fwd += 1
        if fwd < n and not _blocked(fwd):
            return fwd
    return split


def save_eis_compaction_checkpoint(
    session_id: str,
    summary_text: str,
    keep_tail: int = 4,
    *,
    max_id: int | None = None,
):
    """Non-destructive EIS compaction checkpoint: keep messages table intact and advance checkpoint cursor."""
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            resolved, prev_upto_id = _load_history_entries(
                con, session_id, 100_000, eis_chat=True, max_id=max_id
            )
            total = len(resolved)
            if total <= keep_tail + 1:
                con.rollback()
                return {
                    "before": total,
                    "after": total,
                    "compacted": False,
                    "upto_message_id": prev_upto_id,
                }
            split = max(0, total - max(0, keep_tail))
            split = _align_split_to_user(
                [str(m.get("role") or "") for m, _, _ in resolved],
                split,
                min_older=2,
                blocked_mask=[bool(is_w) for _, _, is_w in resolved],
            )
            if split <= 1:
                con.rollback()
                return {
                    "before": total,
                    "after": total,
                    "compacted": False,
                    "upto_message_id": prev_upto_id,
                }
            new_upto_id = max(mid for _, mid, _ in resolved[:split])
            if new_upto_id <= prev_upto_id:
                con.rollback()
                return {
                    "before": total,
                    "after": total,
                    "compacted": False,
                    "upto_message_id": prev_upto_id,
                }
            now = time.time()
            con.execute(
                "insert into session_state(session_id, updated, eis_checkpoint_summary, eis_checkpoint_upto_id) "
                "values(?,?,?,?) "
                "on conflict(session_id) do update set "
                "eis_checkpoint_summary=excluded.eis_checkpoint_summary, "
                "eis_checkpoint_upto_id=excluded.eis_checkpoint_upto_id, "
                "updated=excluded.updated",
                (session_id, now, summary_text, int(new_upto_id)),
            )
            con.execute("update sessions set updated=? where id=?", (now, session_id))
            con.commit()
            after = (total - split) + 1
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    return {
        "before": total,
        "after": after,
        "compacted": True,
        "upto_message_id": int(new_upto_id),
    }


def sessions(limit: int = 50, project_id: str | None = None,
             owner: str | None = None, allow_legacy: bool = False) -> list[dict]:
    wheres: list[str] = []
    args: list[Any] = []
    if project_id is not None:
        wheres.append("project_id=?")
        args.append(project_id)
    clause, oparams = _owner_clause(owner, allow_legacy)
    if clause:
        wheres.append(clause)
        args.extend(oparams)
    where_sql = ("where " + " and ".join(wheres)) if wheres else ""
    args.append(limit)
    with closing(_con()) as con:
        rows = con.execute(
            f"select id, title, model, created, updated, project_id, tone, owner from sessions {where_sql} "
            "order by updated desc limit ?",
            args,
        ).fetchall()
    return [{
        "id": r["id"], "title": r["title"] or "(untitled)", "model": r["model"],
        "updated": r["updated"], "project_id": r["project_id"] or "",
        "tone": r["tone"] or "balanced", "owner": r["owner"] or "",
    } for r in rows]


def messages(session_id: str, limit: int | None = 500, before_id: int | None = None) -> list[dict]:
    lim = max(1, min(500 if limit is None else int(limit), 2000))
    with closing(_con()) as con:
        if before_id is not None:
            bid = int(before_id)
            if bid <= 0:
                return []
            rows = con.execute(
                "select id, role, content, extra, created from messages "
                "where session_id=? and id<? order by id desc limit ?",
                (session_id, bid, lim),
            ).fetchall()
        else:
            rows = con.execute(
                "select id, role, content, extra, created from messages "
                "where session_id=? order by id desc limit ?",
                (session_id, lim),
            ).fetchall()
    rows.reverse()
    return [
        {
            "id": r["id"],
            "role": r["role"],
            "content": r["content"],
            "extra": _parse_extra(r["extra"]),
            "created": r["created"],
        }
        for r in rows
    ]


def last_catalog_reply(session_id: str, owner: str) -> dict:
    """Only a saved assistant reply can advance the catalog dialogue."""
    with closing(_con()) as con:
        row = con.execute(
            "select m.extra from messages m join sessions s on s.id=m.session_id "
            "where s.id=? and s.owner=? and m.role='assistant' order by m.id desc limit 1",
            (session_id, owner),
        ).fetchone()
    return (_parse_extra(row["extra"]).get("catalog") or {}) if row else {}


def max_message_id(session_id: str) -> int:
    with closing(_con()) as con:
        row = con.execute("select coalesce(max(id), 0) as mid from messages where session_id=?", (session_id,)).fetchone()
    return int(row["mid"] or 0) if row else 0


def replace_with_summary(session_id: str, summary_text: str, keep_tail: int = 4,
                         extra_meta: dict[str, Any] | None = None,
                         max_id: int | None = None) -> dict[str, Any]:
    """Explicit /compact checkpoint: replace older messages cleanly without splitting tool pairs."""
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            rows = con.execute(
                "select id, role, content, extra, created from messages where session_id=? order by id asc",
                (session_id,),
            ).fetchall()
            if max_id is not None and max_id > 0:
                eligible = [r for r in rows if int(r["id"]) <= int(max_id)]
                concurrent_tail = [r for r in rows if int(r["id"]) > int(max_id)]
            else:
                eligible = list(rows)
                concurrent_tail = []
            if len(eligible) <= keep_tail + 1:
                con.rollback()
                return {"before": len(rows), "after": len(rows), "compacted": False}
            split = max(0, len(eligible) - max(0, keep_tail))
            split = _align_split_to_user(
                [str(r["role"] or "") for r in eligible],
                split,
                min_older=2,
            )
            if split <= 1:
                con.rollback()
                return {"before": len(rows), "after": len(rows), "compacted": False}
            tail = eligible[split:]
            con.execute("delete from messages where session_id=?", (session_id,))
            now = time.time()
            meta = {"compacted": True, **(extra_meta or {})}
            con.execute(
                "insert into messages(session_id, role, content, extra, created) values(?,?,?,?,?)",
                (session_id, "assistant", summary_text, json.dumps(meta, ensure_ascii=False), now),
            )
            for r in (*tail, *concurrent_tail):
                con.execute(
                    "insert into messages(session_id, role, content, extra, created) values(?,?,?,?,?)",
                    (session_id, r["role"], r["content"], r["extra"], r["created"]),
                )
            con.execute("update sessions set updated=? where id=?", (now, session_id))
            con.commit()
            after = len(tail) + len(concurrent_tail) + 1
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    return {"before": len(rows), "after": after, "compacted": True}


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


def _merge_state_list(existing: list[str], incoming: list[str] | None, cap: int) -> list[str]:
    if incoming is None:
        return existing[:cap]
    seen: set[str] = set()
    merged: list[str] = []
    for item in [*existing, *incoming]:
        clean = str(item or "").strip()
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        merged.append(clean[:300])
        if len(merged) >= cap:
            break
    return merged


def get_session_state(session_id: str) -> dict[str, Any] | None:
    """Return durable external progress/constraints state for a session, if any."""
    with closing(_con()) as con:
        row = con.execute(
            "select session_id, goal, constraints_json, completed_json, next_steps_json, "
            "touched_files_json, compaction_count, updated from session_state where session_id=?",
            (session_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "session_id": row["session_id"],
        "goal": row["goal"] or "",
        "constraints": json.loads(row["constraints_json"] or "[]"),
        "completed": json.loads(row["completed_json"] or "[]"),
        "next_steps": json.loads(row["next_steps_json"] or "[]"),
        "touched_files": json.loads(row["touched_files_json"] or "[]"),
        "compaction_count": int(row["compaction_count"] or 0),
        "updated": float(row["updated"] or 0.0),
    }


def upsert_session_state(
    session_id: str,
    *,
    goal: str | None = None,
    constraints: list[str] | None = None,
    completed: list[str] | None = None,
    next_steps: list[str] | None = None,
    touched_files: list[str] | None = None,
    increment_compactions: bool = False,
) -> dict[str, Any]:
    """Create or merge durable external state for long-horizon sessions atomically."""
    now = time.time()
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute(
                "select session_id, goal, constraints_json, completed_json, next_steps_json, "
                "touched_files_json, compaction_count, updated from session_state where session_id=?",
                (session_id,),
            ).fetchone()
            if row:
                cur = {
                    "goal": row["goal"] or "",
                    "constraints": json.loads(row["constraints_json"] or "[]"),
                    "completed": json.loads(row["completed_json"] or "[]"),
                    "next_steps": json.loads(row["next_steps_json"] or "[]"),
                    "touched_files": json.loads(row["touched_files_json"] or "[]"),
                    "compaction_count": int(row["compaction_count"] or 0),
                }
            else:
                cur = {
                    "goal": "",
                    "constraints": [],
                    "completed": [],
                    "next_steps": [],
                    "touched_files": [],
                    "compaction_count": 0,
                }
            eff_goal = cur["goal"]
            if goal is not None and str(goal).strip() and not eff_goal:
                eff_goal = str(goal).strip()[:500]
            eff_constraints = _merge_state_list(cur["constraints"], constraints, 20)
            eff_completed = _merge_state_list(cur["completed"], completed, 30)
            eff_next = _merge_state_list([], next_steps, 15) if next_steps is not None else cur["next_steps"][:15]
            eff_files = _merge_state_list(cur["touched_files"], touched_files, 50)
            comp_count = int(cur["compaction_count"]) + (1 if increment_compactions else 0)
            con.execute(
                "insert into session_state(session_id, goal, constraints_json, completed_json, "
                "next_steps_json, touched_files_json, compaction_count, updated) values(?,?,?,?,?,?,?,?) "
                "on conflict(session_id) do update set goal=excluded.goal, "
                "constraints_json=excluded.constraints_json, completed_json=excluded.completed_json, "
                "next_steps_json=excluded.next_steps_json, touched_files_json=excluded.touched_files_json, "
                "compaction_count=excluded.compaction_count, updated=excluded.updated",
                (
                    session_id,
                    eff_goal,
                    json.dumps(eff_constraints, ensure_ascii=False),
                    json.dumps(eff_completed, ensure_ascii=False),
                    json.dumps(eff_next, ensure_ascii=False),
                    json.dumps(eff_files, ensure_ascii=False),
                    comp_count,
                    now,
                ),
            )
            con.commit()
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    return {
        "session_id": session_id,
        "goal": eff_goal,
        "constraints": eff_constraints,
        "completed": eff_completed,
        "next_steps": eff_next,
        "touched_files": eff_files,
        "compaction_count": comp_count,
        "updated": now,
    }


_CTX_SOURCE_ID_RE = re.compile(r"""['"]?source_id['"]?\s*[:=]\s*['"](ctx_[A-Za-z0-9_-]+)['"]""")


def mask_stored_tool_outputs(session_id: str, keep_tail: int, min_chars: int) -> int:
    """Persist Tier 1 observation masking in SQLite so masked outputs stay masked across turns."""
    with closing(_con()) as con:
        rows = con.execute(
            "select id, role, content, extra from messages where session_id=? order by id asc",
            (session_id,),
        ).fetchall()
        cutoff = max(1, len(rows) - max(1, keep_tail))
        masked = 0
        for row in rows[:cutoff]:
            if row["role"] != "tool":
                continue
            content = row["content"] or ""
            if len(content) <= min_chars or content.startswith("[Observation masked:"):
                continue
            extra = _parse_extra(row["extra"])
            tname = extra.get("name") or "tool"
            src_matches = _CTX_SOURCE_ID_RE.findall(content)
            src_note = (
                f"; source_id='{src_matches[-1]}' (call ctx_search to read)"
                if src_matches
                else ""
            )
            stub = f"[Observation masked: tool={tname}, original={len(content)} chars{src_note}; head={content[:220]!r}...]"
            extra["masked"] = True
            con.execute(
                "update messages set content=?, extra=? where id=?",
                (stub, json.dumps(extra, ensure_ascii=False), row["id"]),
            )
            masked += 1
        if masked:
            con.execute("update sessions set updated=? where id=?", (time.time(), session_id))
            con.commit()
    return masked


def drop(session_id: str, owner: str | None = None, allow_legacy: bool = False) -> bool:
    if owner is not None and not get_session(session_id, owner=owner, allow_legacy=allow_legacy):
        return False
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("delete from messages where session_id=?", (session_id,))
        con.execute("delete from compaction_snapshots where session_id=?", (session_id,))
        con.execute("delete from session_state where session_id=?", (session_id,))
        con.execute("delete from turns where session_id=?", (session_id,))
        cur = con.execute("delete from sessions where id=?", (session_id,))
        con.commit()
        return cur.rowcount > 0


def drop_all_sessions_ids(owner: str, allow_legacy: bool = False) -> list[str]:
    clause, params = _owner_clause(owner, allow_legacy)
    where_sql = f"where {clause}" if clause else ""
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            rows = con.execute(f"select id from sessions {where_sql}", params).fetchall()
            sids = [str(r["id"]) for r in rows]
            if not sids:
                con.rollback()
                return []
            for offset in range(0, len(sids), 500):
                batch = sids[offset:offset + 500]
                placeholders = ",".join("?" for _ in batch)
                con.execute(f"delete from messages where session_id in ({placeholders})", batch)
                con.execute(f"delete from compaction_snapshots where session_id in ({placeholders})", batch)
                con.execute(f"delete from session_state where session_id in ({placeholders})", batch)
                con.execute(f"delete from turns where session_id in ({placeholders})", batch)
                con.execute(f"delete from sessions where id in ({placeholders})", batch)
            con.commit()
            return sids
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise


def drop_all_sessions(owner: str, allow_legacy: bool = False) -> int:
    return len(drop_all_sessions_ids(owner=owner, allow_legacy=allow_legacy))


def export_account_data(owner: str, allow_legacy: bool = False) -> dict[str, Any]:
    sess_list = sessions(limit=500, owner=owner, allow_legacy=allow_legacy)
    exported_sessions = [
        {**s, "messages": messages(s["id"], limit=1000)}
        for s in sess_list
    ]
    return {
        "exported_at": time.time(),
        "username": owner,
        "projects": list_projects(owner=owner, allow_legacy=allow_legacy),
        "memories": list_memories(owner=owner, allow_legacy=allow_legacy),
        "sessions": exported_sessions,
    }


# ---------------------------------------------------------------- projects

def list_projects(owner: str | None = None, allow_legacy: bool = False) -> list[dict[str, Any]]:
    clause, params = _owner_clause(owner, allow_legacy)
    where_sql = f"where {clause}" if clause else ""
    with closing(_con()) as con:
        rows = con.execute(
            f"select id, name, description, instructions, tone, kind, workspace_path, ssh_host, owner, created, updated "
            f"from projects {where_sql} order by updated desc",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def get_project(project_id: str, owner: str | None = None, allow_legacy: bool = False) -> dict[str, Any] | None:
    if not project_id:
        return None
    clause, params = _owner_clause(owner, allow_legacy)
    q = "select id, name, description, instructions, tone, kind, workspace_path, ssh_host, owner, created, updated from projects where id=?"
    args: list[Any] = [project_id]
    if clause:
        q += f" and {clause}"
        args.extend(params)
    with closing(_con()) as con:
        row = con.execute(q, args).fetchone()
    return dict(row) if row else None


def create_project(name: str, description: str = "", instructions: str = "",
                   tone: str = "balanced", kind: str = "local",
                   workspace_path: str = "", ssh_host: str = "", owner: str = "") -> dict[str, Any]:
    pid = "proj_" + uuid.uuid4().hex[:10]
    now = time.time()
    eff_kind = "remote" if kind == "remote" else "local"
    with closing(_con()) as con:
        con.execute(
            "insert into projects(id, name, description, instructions, tone, kind, workspace_path, ssh_host, owner, created, updated) "
            "values(?,?,?,?,?,?,?,?,?,?,?)",
            (
                pid, name.strip()[:120] or "Untitled Project", description.strip(),
                instructions.strip(), tone or "balanced", eff_kind,
                (workspace_path or "").strip(), (ssh_host or "").strip(), owner or "", now, now,
            ),
        )
        con.commit()
    return get_project(pid) or {"id": pid}


def update_project(project_id: str, name: str | None = None, description: str | None = None,
                   instructions: str | None = None, tone: str | None = None,
                   kind: str | None = None, workspace_path: str | None = None,
                   ssh_host: str | None = None, owner: str | None = None,
                   allow_legacy: bool = False) -> dict[str, Any] | None:
    if not get_project(project_id, owner=owner, allow_legacy=allow_legacy):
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
    if kind is not None:
        sets.append("kind=?")
        vals.append("remote" if kind == "remote" else "local")
    if workspace_path is not None:
        sets.append("workspace_path=?")
        vals.append(workspace_path.strip())
    if ssh_host is not None:
        sets.append("ssh_host=?")
        vals.append(ssh_host.strip())
    vals.append(project_id)
    with closing(_con()) as con:
        con.execute(f"update projects set {', '.join(sets)} where id=?", vals)
        con.commit()
    return get_project(project_id, owner=owner, allow_legacy=allow_legacy)


def delete_project(project_id: str, owner: str | None = None, allow_legacy: bool = False) -> bool:
    if not get_project(project_id, owner=owner, allow_legacy=allow_legacy):
        return False
    with closing(_con()) as con:
        con.execute("update sessions set project_id='' where project_id=?", (project_id,))
        cur = con.execute("delete from projects where id=?", (project_id,))
        con.commit()
        deleted = cur.rowcount > 0
    return deleted


# ---------------------------------------------------------------- explicit memory

MEMORY_CATEGORIES = frozenset({"profile", "project", "session", "procedural", "general"})


def normalize_memory_category(category: str | None) -> str:
    clean = (category or "general").strip().lower()
    return clean if clean in MEMORY_CATEGORIES else "general"


def list_memories(
    scope: str | None = None,
    owner: str | None = None,
    allow_legacy: bool = False,
    category: str | None = None,
) -> list[dict[str, Any]]:
    wheres: list[str] = []
    args: list[Any] = []
    if scope is not None:
        wheres.append("scope=?")
        args.append(scope)
    if category is not None and category.strip():
        wheres.append("category=?")
        args.append(normalize_memory_category(category))
    clause, oparams = _owner_clause(owner, allow_legacy)
    if clause:
        wheres.append(clause)
        args.extend(oparams)
    where_sql = ("where " + " and ".join(wheres)) if wheres else ""
    with closing(_con()) as con:
        rows = con.execute(
            f"select id, scope, content, enabled, owner, category, created, updated from memories {where_sql} order by updated desc",
            args,
        ).fetchall()
    return [{**dict(r), "enabled": bool(r["enabled"])} for r in rows]


def active_memories(project_id: str = "", owner: str | None = None, allow_legacy: bool = False) -> list[dict[str, Any]]:
    scopes = ["global"]
    if project_id:
        scopes.append(project_id)
    args: list[Any] = list(scopes)
    clause, oparams = _owner_clause(owner, allow_legacy)
    owner_sql = f"and {clause}" if clause else ""
    args.extend(oparams)
    with closing(_con()) as con:
        q = (
            "select id, scope, content, enabled, owner, category, created, updated from ("
            f"select id, scope, content, enabled, owner, category, created, updated from memories "
            f"where enabled=1 and scope in ({','.join('?' for _ in scopes)}) {owner_sql} "
            "order by created desc, id desc limit 40"
            ") order by created asc, id asc"
        )
        rows = con.execute(q, args).fetchall()
    return [{**dict(r), "enabled": True} for r in rows]


def add_memory(
    content: str,
    scope: str = "global",
    owner: str = "",
    category: str = "general",
) -> dict[str, Any]:
    mid = "mem_" + uuid.uuid4().hex[:10]
    now = time.time()
    cat = normalize_memory_category(category)
    with closing(_con()) as con:
        con.execute(
            "insert into memories(id, scope, content, enabled, owner, category, created, updated) values(?,?,?,?,?,?,?,?)",
            (mid, (scope or "global").strip() or "global", content.strip()[:2000], 1, owner or "", cat, now, now),
        )
        con.commit()
        row = con.execute(
            "select id, scope, content, enabled, owner, category, created, updated from memories where id=?",
            (mid,),
        ).fetchone()
    return {**dict(row), "enabled": bool(row["enabled"])}


def add_memory_if_new(content: str, scope: str = "global",
                      owner: str = "", allow_legacy: bool = False,
                      category: str = "general") -> dict[str, Any] | None:
    cleaned = content.strip()[:2000]
    if not cleaned:
        return None
    eff_scope = (scope or "global").strip() or "global"
    clause, oparams = _owner_clause(owner, allow_legacy)
    owner_sql = f"and {clause}" if clause else ""
    with closing(_con()) as con:
        existing = con.execute(
            f"select 1 from memories where scope=? {owner_sql} and lower(trim(content))=lower(trim(?)) limit 1",
            [eff_scope, *oparams, cleaned],
        ).fetchone()
    if existing:
        return None
    return add_memory(cleaned, scope=eff_scope, owner=owner, category=category)


def update_memory(memory_id: str, content: str | None = None,
                  enabled: bool | None = None, scope: str | None = None,
                  category: str | None = None,
                  owner: str | None = None, allow_legacy: bool = False) -> dict[str, Any] | None:
    clause, oparams = _owner_clause(owner, allow_legacy)
    owner_sql = f"and {clause}" if clause else ""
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
    if category is not None:
        sets.append("category=?")
        vals.append(normalize_memory_category(category))
    vals.append(memory_id)
    with closing(_con()) as con:
        existing = con.execute(
            f"select id from memories where id=? {owner_sql}",
            [memory_id, *oparams],
        ).fetchone()
        if not existing:
            return None
        con.execute(f"update memories set {', '.join(sets)} where id=?", vals)
        con.commit()
        row = con.execute(
            "select id, scope, content, enabled, owner, category, created, updated from memories where id=?",
            (memory_id,),
        ).fetchone()
    return {**dict(row), "enabled": bool(row["enabled"])}


def delete_memory(memory_id: str, owner: str | None = None, allow_legacy: bool = False) -> bool:
    clause, oparams = _owner_clause(owner, allow_legacy)
    owner_sql = f"and {clause}" if clause else ""
    with closing(_con()) as con:
        cur = con.execute(f"delete from memories where id=? {owner_sql}", [memory_id, *oparams])
        con.commit()
        ok = cur.rowcount > 0
    return ok


# ---------------------------------------------------------------- durable turns

_TERMINAL_TURN_STATUSES = frozenset({"completed", "failed", "cancelled", "interrupted"})


def _turn_dict(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def create_turn(
    turn_id: str,
    session_id: str,
    owner: str = "",
    model: str = "",
    trace_id: str = "",
) -> dict[str, Any]:
    now = time.time()
    tid = (turn_id or "").strip() or f"turn_{uuid.uuid4().hex[:12]}"
    eff_owner = owner or ""
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "insert into turns(id, session_id, owner, model, status, steps, error, started, updated, finished, trace_id) "
            "values(?,?,?,?,?,?,?,?,?,?,?)",
            (tid, session_id, eff_owner, model or "", "working", 0, "", now, now, None, (trace_id or "").strip()),
        )
        con.commit()
        row = con.execute("select * from turns where id=?", (tid,)).fetchone()
    return _turn_dict(row)


def update_turn(
    turn_id: str,
    *,
    status: str | None = None,
    steps: int | None = None,
    error: str | None = None,
    finished: float | None = None,
    trace_id: str | None = None,
    ttft_ms: float | None = None,
    decode_tok_s: float | None = None,
    wall_ms: float | None = None,
) -> dict[str, Any] | None:
    now = time.time()
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        cur_row = con.execute("select * from turns where id=?", (turn_id,)).fetchone()
        if not cur_row:
            con.rollback()
            return None
        # Terminal turn statuses are immutable so late/raced updates cannot overwrite them.
        if cur_row["status"] in _TERMINAL_TURN_STATUSES:
            con.rollback()
            return _turn_dict(cur_row)
        sets: list[str] = ["updated=?"]
        vals: list[Any] = [now]
        if status is not None:
            sets.append("status=?")
            vals.append(status)
        if steps is not None:
            sets.append("steps=?")
            vals.append(int(steps))
        if error is not None:
            sets.append("error=?")
            vals.append(str(error)[:2000])
        if finished is not None:
            sets.append("finished=?")
            vals.append(float(finished))
        if trace_id is not None:
            sets.append("trace_id=?")
            vals.append(str(trace_id))
        if ttft_ms is not None:
            sets.append("ttft_ms=?")
            vals.append(float(ttft_ms))
        if decode_tok_s is not None:
            sets.append("decode_tok_s=?")
            vals.append(float(decode_tok_s))
        if wall_ms is not None:
            sets.append("wall_ms=?")
            vals.append(float(wall_ms))
        vals.append(turn_id)
        con.execute(f"update turns set {', '.join(sets)} where id=? and status='working'", vals)
        con.commit()
        row = con.execute("select * from turns where id=?", (turn_id,)).fetchone()
    return _turn_dict(row) if row else None


def get_turn(turn_id: str, owner: str | None = None, allow_legacy: bool = False) -> dict[str, Any] | None:
    clause, oparams = _owner_clause(owner, allow_legacy)
    owner_sql = f"and {clause}" if clause else ""
    with closing(_con()) as con:
        row = con.execute(
            f"select * from turns where id=? {owner_sql}",
            [turn_id, *oparams],
        ).fetchone()
    return _turn_dict(row) if row else None


def turn_exists_for_trace(
    trace_id: str,
    owner: str | None = None,
    allow_legacy: bool = False,
) -> bool:
    tid = (trace_id or "").strip()
    if not tid:
        return False
    clause, oparams = _owner_clause(owner, allow_legacy)
    owner_sql = f"and {clause}" if clause else ""
    with closing(_con()) as con:
        row = con.execute(
            f"select 1 from turns where trace_id=? {owner_sql} limit 1",
            [tid, *oparams],
        ).fetchone()
    return row is not None


def list_turns(
    session_id: str | None = None,
    owner: str | None = None,
    allow_legacy: bool = False,
    limit: int = 50,
) -> list[dict[str, Any]]:
    eff_limit = max(1, min(int(limit), 200))
    where: list[str] = []
    params: list[Any] = []
    clause, oparams = _owner_clause(owner, allow_legacy)
    if clause:
        where.append(clause)
        params.extend(oparams)
    if session_id:
        where.append("session_id=?")
        params.append(session_id)
    where_sql = ("where " + " and ".join(where)) if where else ""
    params.append(eff_limit)
    with closing(_con()) as con:
        rows = con.execute(
            f"select * from turns {where_sql} order by started desc limit ?",
            params,
        ).fetchall()
    return [_turn_dict(r) for r in rows]


def recover_interrupted_turns(reason: str = "agent process restarted while turn was in flight") -> int:
    now = time.time()
    with closing(_con()) as con:
        cur = con.execute(
            "update turns set status='interrupted', error=?, updated=?, finished=? where status='working'",
            (reason[:2000], now, now),
        )
        con.commit()
        return int(cur.rowcount or 0)


def prune_old_records(retention_days: int | None = None) -> dict[str, int]:
    """Prune old service tables (compaction_snapshots, terminal turns/workflows) while never deleting messages/memories."""
    if retention_days is None:
        raw_env = (os.environ.get("MIYORI_RETENTION_DAYS") or "90").strip()
        try:
            eff_days = int(raw_env)
        except ValueError:
            eff_days = 90
    else:
        eff_days = int(retention_days)
    counts = {"compaction_snapshots": 0, "turns": 0, "workflows": 0, "workflow_steps": 0}
    if eff_days <= 0:
        return counts
    cutoff = time.time() - (eff_days * 86400.0)
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            cur_snap = con.execute("delete from compaction_snapshots where created < ?", (cutoff,))
            counts["compaction_snapshots"] = max(0, int(cur_snap.rowcount or 0))
            cur_turns = con.execute(
                "delete from turns where status != 'working' and max(coalesce(finished, 0), updated, started) < ? "
                "and not (status in ('cancelled', 'interrupted') "
                "and exists (select 1 from messages m where m.session_id = turns.session_id))",
                (cutoff,),
            )
            counts["turns"] = max(0, int(cur_turns.rowcount or 0))
            has_wf = con.execute(
                "select 1 from sqlite_master where type='table' and name='workflows'"
            ).fetchone()
            if has_wf:
                has_steps = con.execute(
                    "select 1 from sqlite_master where type='table' and name='workflow_steps'"
                ).fetchone()
                if has_steps:
                    cur_steps = con.execute(
                        "delete from workflow_steps where workflow_id in ("
                        "select id from workflows where status in ('completed', 'failed', 'cancelled') and updated < ?"
                        ")",
                        (cutoff,),
                    )
                    counts["workflow_steps"] = max(0, int(cur_steps.rowcount or 0))
                cur_wf = con.execute(
                    "delete from workflows where status in ('completed', 'failed', 'cancelled') and updated < ?",
                    (cutoff,),
                )
                counts["workflows"] = max(0, int(cur_wf.rowcount or 0))
            con.commit()
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
        with suppress(sqlite3.OperationalError):
            con.execute("PRAGMA wal_checkpoint(PASSIVE)")
    return counts
