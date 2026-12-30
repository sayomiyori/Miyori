"""SQLite durable workflows and bounded subagent concurrency pool (Phase 2).

Provides lightweight local durability on top of Miyori's SQLite WAL store without
requiring an external Temporal server cluster (ADR-0011).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, closing
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Awaitable, Callable
import uuid

from . import store

_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()

TERMINAL_WORKFLOW_STATES = frozenset({"completed", "failed", "cancelled"})
VALID_WORKFLOW_STATES = frozenset({"pending", "running", "paused", "completed", "failed", "cancelled"})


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
                    con.execute("""CREATE TABLE IF NOT EXISTS workflows(
                        id TEXT PRIMARY KEY,
                        owner TEXT NOT NULL DEFAULT '',
                        session_id TEXT NOT NULL DEFAULT '',
                        title TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL,
                        state_json TEXT NOT NULL DEFAULT '{}',
                        max_concurrency INTEGER NOT NULL DEFAULT 3,
                        created REAL NOT NULL,
                        updated REAL NOT NULL,
                        error TEXT NOT NULL DEFAULT '')""")
                    con.execute("CREATE INDEX IF NOT EXISTS wf_owner_idx ON workflows(owner, status, updated)")
                    con.execute("""CREATE TABLE IF NOT EXISTS workflow_steps(
                        id TEXT PRIMARY KEY,
                        workflow_id TEXT NOT NULL,
                        step_idx INTEGER NOT NULL,
                        name TEXT NOT NULL,
                        status TEXT NOT NULL,
                        input_json TEXT NOT NULL DEFAULT '{}',
                        output_json TEXT NOT NULL DEFAULT '{}',
                        attempts INTEGER NOT NULL DEFAULT 0,
                        max_attempts INTEGER NOT NULL DEFAULT 2,
                        started_at REAL,
                        finished_at REAL,
                        error TEXT NOT NULL DEFAULT '')""")
                    con.execute("CREATE INDEX IF NOT EXISTS wf_steps_idx ON workflow_steps(workflow_id, step_idx)")
                    con.commit()
                    _INITIALIZED_DBS.add(resolved)
                    store._chmod_private_db(db_path)
    except Exception:
        con.close()
        raise
    return con


def _owner_filter(owner: str | None, allow_legacy: bool, include_all: bool) -> tuple[str, list[Any]]:
    if include_all or owner is None:
        return "1=1", []
    if allow_legacy:
        return "(owner=? OR owner='')", [owner]
    return "owner=?", [owner]


def _json_loads(raw: str | None, fallback: Any) -> Any:
    try:
        return json.loads(raw or "")
    except ValueError:
        return fallback


def _serialize_step(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "workflow_id": row["workflow_id"],
        "step_idx": int(row["step_idx"]),
        "name": row["name"],
        "status": row["status"],
        "input": _json_loads(row["input_json"], {}),
        "output": _json_loads(row["output_json"], {}),
        "attempts": int(row["attempts"]),
        "max_attempts": int(row["max_attempts"]),
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "error": row["error"],
    }


def _serialize_workflow(row: sqlite3.Row, steps: list[sqlite3.Row] | None = None) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "owner": row["owner"],
        "session_id": row["session_id"],
        "title": row["title"],
        "status": row["status"],
        "state": _json_loads(row["state_json"], {}),
        "max_concurrency": int(row["max_concurrency"]),
        "created": row["created"],
        "updated": row["updated"],
        "error": row["error"],
    }
    if steps is not None:
        data["steps"] = [_serialize_step(s) for s in steps]
    return data


def recover_interrupted_workflows() -> int:
    """Mark stale running workflows and steps from a prior process crash as paused."""
    now = time.time()
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        cur_wf = con.execute(
            "UPDATE workflows SET status='paused', error='interrupted_by_restart', updated=? WHERE status='running'",
            (now,),
        )
        cur_st = con.execute(
            "UPDATE workflow_steps SET status='paused', error='interrupted_by_restart', finished_at=? "
            "WHERE status='running'",
            (now,),
        )
        con.commit()
    return int(cur_wf.rowcount or 0) + int(cur_st.rowcount or 0)


def create_workflow(
    owner: str,
    title: str,
    steps: list[dict[str, Any]],
    *,
    session_id: str = "",
    max_concurrency: int = 3,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    clean_title = (title or "").strip()[:160] or "Workflow"
    eff_conc = max(1, min(16, int(max_concurrency or 3)))
    wf_id = "wf_" + uuid.uuid4().hex[:12]
    now = time.time()
    step_list = list(steps or [])
    if not step_list:
        raise ValueError("workflow requires at least one step")

    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT INTO workflows(id, owner, session_id, title, status, state_json, max_concurrency, created, updated, error) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                wf_id,
                (owner or "").strip(),
                (session_id or "").strip(),
                clean_title,
                "pending",
                json.dumps(state or {}, ensure_ascii=False),
                eff_conc,
                now,
                now,
                "",
            ),
        )
        for idx, spec in enumerate(step_list):
            if not isinstance(spec, dict):
                raise ValueError("each workflow step must be an object")
            st_id = f"wfs_{uuid.uuid4().hex[:12]}"
            name = str(spec.get("name") or f"step-{idx + 1}").strip()[:120]
            max_att = max(1, min(10, int(spec.get("max_attempts") or 2)))
            inp = spec.get("input") if isinstance(spec.get("input"), dict) else {}
            con.execute(
                "INSERT INTO workflow_steps(id, workflow_id, step_idx, name, status, input_json, output_json, attempts, max_attempts) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    st_id,
                    wf_id,
                    idx,
                    name,
                    "pending",
                    json.dumps(inp, ensure_ascii=False),
                    "{}",
                    0,
                    max_att,
                ),
            )
        con.commit()
    wf = get_workflow(wf_id, include_all=True)
    assert wf is not None
    return wf


def list_workflows(
    owner: str | None = None,
    *,
    limit: int = 50,
    allow_legacy: bool = False,
    include_all: bool = False,
) -> list[dict[str, Any]]:
    where_sql, args = _owner_filter(owner, allow_legacy, include_all)
    lim = max(1, min(200, int(limit or 50)))
    with closing(_con()) as con:
        rows = con.execute(
            f"SELECT * FROM workflows WHERE {where_sql} ORDER BY updated DESC LIMIT ?",
            [*args, lim],
        ).fetchall()
    return [_serialize_workflow(r) for r in rows]


def get_workflow(
    wf_id: str,
    owner: str | None = None,
    *,
    allow_legacy: bool = False,
    include_all: bool = False,
) -> dict[str, Any] | None:
    where_sql, args = _owner_filter(owner, allow_legacy, include_all)
    with closing(_con()) as con:
        row = con.execute(
            f"SELECT * FROM workflows WHERE id=? AND {where_sql}",
            [wf_id, *args],
        ).fetchone()
        if row is None:
            return None
        steps = con.execute(
            "SELECT * FROM workflow_steps WHERE workflow_id=? ORDER BY step_idx ASC",
            (wf_id,),
        ).fetchall()
    return _serialize_workflow(row, steps)


def cancel_workflow(
    wf_id: str,
    owner: str | None = None,
    *,
    allow_legacy: bool = False,
    include_all: bool = False,
) -> dict[str, Any] | None:
    where_sql, args = _owner_filter(owner, allow_legacy, include_all)
    now = time.time()
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            f"SELECT status FROM workflows WHERE id=? AND {where_sql}",
            [wf_id, *args],
        ).fetchone()
        if row is None:
            con.rollback()
            return None
        if row["status"] not in TERMINAL_WORKFLOW_STATES:
            con.execute(
                "UPDATE workflows SET status='cancelled', error='cancelled_by_user', updated=? WHERE id=?",
                (now, wf_id),
            )
            con.execute(
                "UPDATE workflow_steps SET status='cancelled', finished_at=?, error='cancelled_by_user' "
                "WHERE workflow_id=? AND status IN ('pending', 'running', 'paused')",
                (now, wf_id),
            )
        con.commit()
    return get_workflow(wf_id, include_all=True)


def _update_step_status(
    step_id: str,
    *,
    status: str,
    attempts: int | None = None,
    output: Any = None,
    error: str | None = None,
    started_at: float | None = None,
    finished_at: float | None = None,
) -> bool:
    sets = ["status=?"]
    vals: list[Any] = [status]
    if attempts is not None:
        sets.append("attempts=?")
        vals.append(int(attempts))
    if output is not None:
        sets.append("output_json=?")
        vals.append(json.dumps(output if isinstance(output, dict) else {"result": output}, ensure_ascii=False))
    if error is not None:
        sets.append("error=?")
        vals.append(str(error)[:500])
    if started_at is not None:
        sets.append("started_at=?")
        vals.append(float(started_at))
    if finished_at is not None:
        sets.append("finished_at=?")
        vals.append(float(finished_at))
    vals.append(step_id)
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            cur = con.execute(
                "SELECT s.status AS step_status, w.status AS wf_status "
                "FROM workflow_steps s JOIN workflows w ON w.id = s.workflow_id "
                "WHERE s.id=?",
                (step_id,),
            ).fetchone()
            if cur is None or cur["step_status"] in ("cancelled", "completed") or cur["wf_status"] == "cancelled":
                con.rollback()
                return False
            con.execute(f"UPDATE workflow_steps SET {', '.join(sets)} WHERE id=?", vals)
            con.commit()
            return True
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise


def _set_workflow_status(wf_id: str, status: str, *, error: str = "", state: dict[str, Any] | None = None) -> None:
    now = time.time()
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            cur = con.execute("SELECT status FROM workflows WHERE id=?", (wf_id,)).fetchone()
            if cur is not None and cur["status"] in TERMINAL_WORKFLOW_STATES:
                con.rollback()
                return
            if state is not None:
                con.execute(
                    "UPDATE workflows SET status=?, error=?, state_json=?, updated=? WHERE id=?",
                    (status, error[:500], json.dumps(state, ensure_ascii=False), now, wf_id),
                )
            else:
                con.execute(
                    "UPDATE workflows SET status=?, error=?, updated=? WHERE id=?",
                    (status, error[:500], now, wf_id),
                )
            con.commit()
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise


async def resume_workflow(
    wf_id: str,
    executor: Callable[[dict[str, Any], dict[str, Any]], Awaitable[Any]] | None = None,
    owner: str | None = None,
    *,
    allow_legacy: bool = False,
    include_all: bool = False,
) -> dict[str, Any] | None:
    """Resume a durable workflow, skipping completed steps and bounding step concurrency."""
    wf = get_workflow(wf_id, owner=owner, allow_legacy=allow_legacy, include_all=include_all)
    if wf is None:
        return None
    if wf["status"] in TERMINAL_WORKFLOW_STATES:
        return wf

    if executor is None:
        _set_workflow_status(wf_id, "pending", error="")
        with closing(_con()) as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                con.execute(
                    "UPDATE workflow_steps SET status='pending', error='' WHERE workflow_id=? AND status='paused'",
                    (wf_id,),
                )
                con.commit()
            except BaseException:
                if con.in_transaction:
                    con.rollback()
                raise
        return get_workflow(wf_id, include_all=True)

    now = time.time()
    with closing(_con()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            cur = con.execute(
                "UPDATE workflows SET status='running', error='', updated=? "
                "WHERE id=? AND status IN ('pending', 'paused')",
                (now, wf_id),
            )
            con.commit()
            acquired = int(cur.rowcount or 0) > 0
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    if not acquired:
        return get_workflow(wf_id, include_all=True)

    wf = get_workflow(wf_id, include_all=True)
    assert wf is not None
    sem = asyncio.Semaphore(max(1, min(16, int(wf["max_concurrency"] or 3))))
    state_lock = asyncio.Lock()
    shared_state = dict(wf.get("state") or {})
    steps = list(wf.get("steps") or [])

    async def _run_step(step: dict[str, Any]) -> tuple[bool, str]:
        if step["status"] == "completed":
            return True, ""
        if step["status"] == "cancelled":
            return False, "cancelled"
        async with sem:
            attempts = int(step.get("attempts") or 0)
            max_attempts = max(1, int(step.get("max_attempts") or 2))
            last_err = ""
            while attempts < max_attempts:
                fresh = get_workflow(wf_id, include_all=True)
                if fresh is None or fresh["status"] == "cancelled":
                    return False, "cancelled"
                attempts += 1
                t_start = time.time()
                if not _update_step_status(step["id"], status="running", attempts=attempts, started_at=t_start, error=""):
                    return False, "cancelled"
                try:
                    out = await executor(step, shared_state)
                    t_end = time.time()
                    _update_step_status(
                        step["id"],
                        status="completed",
                        attempts=attempts,
                        output=out if out is not None else {"ok": True},
                        finished_at=t_end,
                        error="",
                    )
                    async with state_lock:
                        _set_workflow_status(wf_id, "running", error="", state=dict(shared_state))
                    return True, ""
                except asyncio.CancelledError:
                    _update_step_status(
                        step["id"],
                        status="paused",
                        attempts=max(0, attempts - 1),
                        finished_at=time.time(),
                        error="cancelled",
                    )
                    raise
                except Exception as exc:  # noqa: BLE001 - durable checkpoint retries
                    last_err = f"{type(exc).__name__}: {exc}"
            _update_step_status(
                step["id"],
                status="failed",
                attempts=attempts,
                finished_at=time.time(),
                error=last_err or "step failed",
            )
            return False, last_err or "step failed"

    pending_steps = [st for st in steps if st["status"] != "completed"]
    tasks = [asyncio.create_task(_run_step(st)) for st in pending_steps]
    try:
        results = await asyncio.gather(*tasks, return_exceptions=False)
    except BaseException:
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        cur_wf = get_workflow(wf_id, include_all=True)
        if cur_wf and cur_wf["status"] == "running":
            _set_workflow_status(wf_id, "paused", error="interrupted", state=dict(shared_state))
        raise
    fresh_after = get_workflow(wf_id, include_all=True)
    if fresh_after and fresh_after["status"] == "cancelled":
        return fresh_after

    failures = [err for ok_flag, err in results if not ok_flag]
    if failures:
        _set_workflow_status(wf_id, "failed", error=failures[0], state=shared_state)
    else:
        _set_workflow_status(wf_id, "completed", error="", state=shared_state)
    return get_workflow(wf_id, include_all=True)


def _max_subagents_from_env() -> int:
    try:
        val = int(os.environ.get("MIYORI_MAX_SUBAGENTS", "3"))
    except ValueError:
        val = 3
    return max(1, min(16, val))


class BoundedSubagentPool:
    """Concurrency gate for parallel subagent loops bound lazily per running event loop."""

    def __init__(self, max_concurrency: int | None = None) -> None:
        self._explicit_max = max_concurrency
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sem: asyncio.Semaphore | None = None
        self._sem_cap: int = 0
        self._active = 0
        self._labels: list[str] = []

    @property
    def max_concurrency(self) -> int:
        if self._explicit_max is not None:
            return max(1, min(16, int(self._explicit_max)))
        return _max_subagents_from_env()

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        cap = self.max_concurrency
        with self._lock:
            if self._sem is None or self._loop is not loop or self._sem_cap != cap:
                self._loop = loop
                self._sem_cap = cap
                self._sem = asyncio.Semaphore(cap)
            return self._sem

    @asynccontextmanager
    async def acquire(self, label: str = "subagent"):
        sem = self._get_semaphore()
        clean_label = (label or "subagent").strip()[:80]
        await sem.acquire()
        with self._lock:
            self._active += 1
            self._labels.append(clean_label)
        try:
            yield
        finally:
            with self._lock:
                self._active = max(0, self._active - 1)
                if clean_label in self._labels:
                    self._labels.remove(clean_label)
            sem.release()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "max_concurrency": self.max_concurrency,
                "active": self._active,
                "labels": list(self._labels),
            }


SUBAGENT_POOL = BoundedSubagentPool()
