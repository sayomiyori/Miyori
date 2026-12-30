"""Outbound HTTP long-polling Device Agent registry & command broker (T-5.1).

Uses zero extra dependencies (no websockets/wsproto): devices connect outbound
over HTTPS/HTTP to `GET /api/devices/poll` and reply via `POST /api/devices/reply/{req_id}`.
"""
from __future__ import annotations

import asyncio
from collections import deque
import concurrent.futures
from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from typing import Any

from . import store

_INIT_LOCK = threading.Lock()
_BROKER_LOCK = threading.Lock()

# Per-device pending outbound commands + async poll waiters:
# device_id -> deque[dict], and set of (loop, asyncio.Event)
_QUEUES: dict[str, deque[dict[str, Any]]] = {}
_WAITERS: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}
_INFLIGHT: dict[str, dict[str, Any]] = {}

VALID_ACTIONS = frozenset({"list_dir", "read_file", "write_file", "run_shell"})
_INITIALIZED_DBS: set[str] = set()
ONLINE_TTL_S = 90.0


def _con() -> sqlite3.Connection:
    db_path = Path(store.DB)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    resolved = str(db_path.resolve())
    store._ensure_private_db_file(db_path)
    con = sqlite3.connect(db_path, timeout=15)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=15000")
        if resolved not in _INITIALIZED_DBS:
            with _INIT_LOCK:
                if resolved not in _INITIALIZED_DBS:
                    con.execute("""CREATE TABLE IF NOT EXISTS devices(
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        owner TEXT NOT NULL DEFAULT '',
                        token_hash TEXT NOT NULL UNIQUE,
                        capabilities_json TEXT NOT NULL DEFAULT '[]',
                        platform TEXT NOT NULL DEFAULT '',
                        root_path TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'offline',
                        created REAL NOT NULL,
                        last_seen REAL,
                        revoked INTEGER NOT NULL DEFAULT 0)""")
                    con.execute("CREATE INDEX IF NOT EXISTS dev_owner ON devices(owner, revoked)")
                    con.execute("""CREATE TABLE IF NOT EXISTS device_pairings(
                        code TEXT PRIMARY KEY,
                        owner TEXT NOT NULL DEFAULT '',
                        name_hint TEXT NOT NULL DEFAULT '',
                        created REAL NOT NULL,
                        expires REAL NOT NULL,
                        used INTEGER NOT NULL DEFAULT 0)""")
                    con.commit()
                    _INITIALIZED_DBS.add(resolved)
                    store._chmod_private_db(db_path)
    except Exception:
        con.close()
        raise
    return con


def _hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def _public_device(row: sqlite3.Row) -> dict[str, Any]:
    try:
        caps = json.loads(row["capabilities_json"] or "[]")
        if not isinstance(caps, list):
            caps = []
    except ValueError:
        caps = []
    last_seen = row["last_seen"]
    if row["revoked"]:
        eff_status = "revoked"
    elif last_seen is not None and (time.time() - float(last_seen)) <= ONLINE_TTL_S:
        eff_status = "online"
    else:
        eff_status = "offline"
    return {
        "id": row["id"],
        "name": row["name"],
        "owner": row["owner"],
        "capabilities": [str(c) for c in caps],
        "platform": row["platform"],
        "root_path": row["root_path"],
        "status": eff_status,
        "created": row["created"],
        "last_seen": last_seen,
        "revoked": bool(row["revoked"]),
    }


def create_pairing(owner: str, name_hint: str = "", ttl_s: int = 600) -> dict[str, Any]:
    now = time.time()
    eff_ttl = max(1, min(int(ttl_s), 3600))
    code = secrets.token_urlsafe(12)
    clean_hint = (name_hint or "").strip()[:80]
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("delete from device_pairings where expires < ?", (now - 3600,))
        con.execute(
            "insert into device_pairings(code, owner, name_hint, created, expires, used) values(?,?,?,?,?,0)",
            (code, owner or "", clean_hint, now, now + eff_ttl),
        )
        con.commit()
    return {"code": code, "owner": owner or "", "name_hint": clean_hint, "expires": now + eff_ttl}


def complete_pairing(
    code: str,
    *,
    name: str = "",
    platform: str = "",
    root_path: str = "",
    capabilities: list[str] | None = None,
) -> dict[str, Any]:
    clean_code = (code or "").strip()
    if not clean_code:
        raise ValueError("pairing code required")
    now = time.time()
    caps = [str(c).strip() for c in (capabilities or []) if str(c).strip() in VALID_ACTIONS]
    if not caps:
        caps = ["list_dir", "read_file"]

    dev_id = "dev_" + secrets.token_hex(6)
    raw_token = "mdev_" + secrets.token_urlsafe(32)
    tok_hash = _hash_token(raw_token)

    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("select * from device_pairings where code=?", (clean_code,)).fetchone()
        if not row:
            con.rollback()
            raise PermissionError("invalid pairing code")
        if int(row["used"] or 0):
            con.rollback()
            raise PermissionError("pairing code already used")
        if float(row["expires"] or 0) < now:
            con.rollback()
            raise PermissionError("pairing code expired")
        con.execute("update device_pairings set used=1 where code=?", (clean_code,))
        dev_name = (name or row["name_hint"] or dev_id).strip()[:80]
        con.execute(
            "insert into devices(id, name, owner, token_hash, capabilities_json, platform, root_path, status, created, last_seen, revoked) "
            "values(?,?,?,?,?,?,?,?,?,?,0)",
            (
                dev_id,
                dev_name,
                str(row["owner"] or ""),
                tok_hash,
                json.dumps(caps),
                (platform or "").strip()[:48],
                (root_path or "").strip()[:260],
                "online",
                now,
                now,
            ),
        )
        con.commit()
        dev_row = con.execute("select * from devices where id=?", (dev_id,)).fetchone()
    return {**_public_device(dev_row), "token": raw_token}


def authenticate_token(token: str) -> dict[str, Any] | None:
    clean = (token or "").strip()
    if not clean:
        return None
    digest = _hash_token(clean)
    now = time.time()
    with closing(_con()) as con:
        row = con.execute("select * from devices where token_hash=? and revoked=0", (digest,)).fetchone()
        if not row:
            return None
        if not hmac.compare_digest(str(row["token_hash"]), digest):
            return None
        con.execute("update devices set status='online', last_seen=? where id=?", (now, row["id"]))
        con.commit()
        updated = con.execute("select * from devices where id=?", (row["id"],)).fetchone()
    return _public_device(updated)


def list_devices(owner: str | None = None, allow_legacy: bool = False) -> list[dict[str, Any]]:
    clause, oparams = store._owner_clause(owner, allow_legacy)
    where = f"where {clause}" if clause else ""
    with closing(_con()) as con:
        rows = con.execute(f"select * from devices {where} order by created desc", oparams).fetchall()
    return [_public_device(r) for r in rows]


def get_device(device_id: str, owner: str | None = None, allow_legacy: bool = False) -> dict[str, Any] | None:
    clause, oparams = store._owner_clause(owner, allow_legacy)
    owner_sql = f"and {clause}" if clause else ""
    with closing(_con()) as con:
        row = con.execute(f"select * from devices where id=? {owner_sql}", [device_id, *oparams]).fetchone()
    return _public_device(row) if row else None


def revoke_owner_devices(owner: str) -> int:
    clean = (owner or "").strip()
    if not clean:
        return 0
    with closing(_con()) as con:
        rows = con.execute("select id from devices where owner=? and revoked=0", (clean,)).fetchall()
        dev_ids = [str(r["id"]) for r in rows]
        if not dev_ids:
            return 0
        ph = ",".join("?" for _ in dev_ids)
        con.execute(f"update devices set revoked=1, status='revoked' where id in ({ph})", dev_ids)
        con.commit()
    for did in dev_ids:
        _wake_device_waiters(did)
        with _BROKER_LOCK:
            _QUEUES.pop(did, None)
            for rid, entry in list(_INFLIGHT.items()):
                if entry.get("device_id") == did:
                    fut = entry.get("future")
                    if fut is not None and not fut.done():
                        try:
                            fut.set_result({"ok": False, "error": "device revoked"})
                        except concurrent.futures.InvalidStateError:
                            pass
                    _INFLIGHT.pop(rid, None)
    return len(dev_ids)


def purge_owner_devices(owner: str) -> int:
    """Atomically purge all pairing codes and devices for a deleted user and clear broker state."""
    clean = (owner or "").strip()
    if not clean:
        return 0
    dev_ids: list[str] = []
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            rows = con.execute("select id from devices where owner=?", (clean,)).fetchall()
            dev_ids = [str(r["id"]) for r in rows]
            cur_pair = con.execute("delete from device_pairings where owner=?", (clean,))
            cur_dev = con.execute("delete from devices where owner=?", (clean,))
            con.commit()
            removed = int(cur_pair.rowcount or 0) + int(cur_dev.rowcount or 0)
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    for did in dev_ids:
        _wake_device_waiters(did)
        with _BROKER_LOCK:
            _QUEUES.pop(did, None)
            for rid, entry in list(_INFLIGHT.items()):
                if entry.get("device_id") == did:
                    fut = entry.get("future")
                    if fut is not None and not fut.done():
                        try:
                            fut.set_result({"ok": False, "error": "device revoked"})
                        except concurrent.futures.InvalidStateError:
                            pass
                    _INFLIGHT.pop(rid, None)
    return max(len(dev_ids), removed)


def revoke_device(device_id: str, owner: str | None = None, allow_legacy: bool = False) -> bool:
    clause, oparams = store._owner_clause(owner, allow_legacy)
    owner_sql = f"and {clause}" if clause else ""
    with closing(_con()) as con:
        cur = con.execute(
            f"update devices set revoked=1, status='revoked' where id=? and revoked=0 {owner_sql}",
            [device_id, *oparams],
        )
        con.commit()
        changed = cur.rowcount > 0
    if changed:
        _wake_device_waiters(device_id)
        with _BROKER_LOCK:
            _QUEUES.pop(device_id, None)
            for rid, entry in list(_INFLIGHT.items()):
                if entry.get("device_id") == device_id:
                    fut = entry.get("future")
                    if fut is not None and not fut.done():
                        try:
                            fut.set_result({"ok": False, "error": f"device {device_id} revoked"})
                        except concurrent.futures.InvalidStateError:
                            pass
                    _INFLIGHT.pop(rid, None)
    return changed


def _wake_device_waiters(device_id: str) -> None:
    with _BROKER_LOCK:
        waiters = list(_WAITERS.get(device_id) or [])
    for loop, ev in waiters:
        try:
            loop.call_soon_threadsafe(ev.set)
        except RuntimeError:
            pass


async def poll_command(device_id: str, timeout: float = 25.0) -> dict[str, Any] | None:
    eff_timeout = max(0.05, min(float(timeout), 30.0))
    loop = asyncio.get_running_loop()
    ev = asyncio.Event()
    waiter = (loop, ev)

    with _BROKER_LOCK:
        q = _QUEUES.setdefault(device_id, deque())
        if q:
            return q.popleft()
        _WAITERS.setdefault(device_id, []).append(waiter)

    try:
        try:
            await asyncio.wait_for(ev.wait(), timeout=eff_timeout)
        except asyncio.TimeoutError:
            return None
        with _BROKER_LOCK:
            q = _QUEUES.get(device_id)
            if q:
                return q.popleft()
            return None
    finally:
        with _BROKER_LOCK:
            lst = _WAITERS.get(device_id)
            if lst and waiter in lst:
                lst.remove(waiter)


def deliver_reply(device_id: str, req_id: str, result: dict[str, Any]) -> bool:
    with _BROKER_LOCK:
        entry = _INFLIGHT.get(req_id)
        if not entry or entry.get("device_id") != device_id:
            return False
        _INFLIGHT.pop(req_id, None)
        fut: concurrent.futures.Future = entry["future"]
    if not fut.done():
        fut.set_result(result)
    return True


def dispatch_sync(
    device_id: str,
    action: str,
    params: dict[str, Any] | None = None,
    *,
    owner: str | None = None,
    allow_legacy: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    clean_id = (device_id or "").strip()
    clean_action = (action or "").strip()
    if clean_action not in VALID_ACTIONS:
        return {"ok": False, "error": f"unsupported device action: {clean_action}"}
    dev = get_device(clean_id, owner=owner, allow_legacy=allow_legacy)
    if not dev or dev["revoked"]:
        return {"ok": False, "error": f"device not found or revoked: {clean_id}"}
    caps = set(dev.get("capabilities") or [])
    if clean_action not in caps:
        return {"ok": False, "error": f"device {clean_id} does not permit action '{clean_action}'"}

    req_id = "dreq_" + secrets.token_hex(8)
    fut: concurrent.futures.Future = concurrent.futures.Future()
    cmd = {"req_id": req_id, "action": clean_action, "params": dict(params or {})}
    eff_timeout = max(0.2, min(float(timeout), 120.0))

    with _BROKER_LOCK:
        _INFLIGHT[req_id] = {"device_id": clean_id, "future": fut, "created": time.time()}
        _QUEUES.setdefault(clean_id, deque()).append(cmd)
    _wake_device_waiters(clean_id)

    try:
        reply = fut.result(timeout=eff_timeout)
        if not isinstance(reply, dict):
            return {"ok": False, "error": "malformed device reply"}
        if not reply.get("ok", True):
            return {"ok": False, "error": str(reply.get("error") or "device command failed")}
        return {"ok": True, "device_id": clean_id, "action": clean_action, "result": reply.get("result")}
    except concurrent.futures.TimeoutError:
        with _BROKER_LOCK:
            _INFLIGHT.pop(req_id, None)
            q = _QUEUES.get(clean_id)
            if q:
                _QUEUES[clean_id] = deque(item for item in q if item.get("req_id") != req_id)
        return {"ok": False, "error": f"device {clean_id} timed out after {eff_timeout:.1f}s"}
