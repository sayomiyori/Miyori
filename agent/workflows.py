"""SQLite durable workflows and bounded subagent concurrency pool (Phase 2).

Provides lightweight local durability on top of Miyori's SQLite WAL store without
requiring an external Temporal server cluster (ADR-0011).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, closing
import copy
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Awaitable, Callable
import uuid
import weakref

from . import store

_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()
_ACTIVE_WF_LOCK = threading.Lock()
_ACTIVE_WORKFLOW_TASKS: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Task[Any]]] = {}
_ACTIVE_WORKFLOW_TURNS: dict[str, set[tuple[asyncio.AbstractEventLoop, str]]] = {}
_SESSION_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, weakref.WeakValueDictionary[str, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)

TERMINAL_WORKFLOW_STATES = frozenset({"completed", "failed", "cancelled"})
VALID_WORKFLOW_STATES = frozenset({"pending", "running", "paused", "completed", "failed", "cancelled"})
_INTERACTIVE_PERMISSION_MODES = frozenset({"ask", "ask_write", "ask_dangerous", "confirm"})


def _session_lock_for(session_id: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = _SESSION_LOCKS.get(loop)
    if locks is None:
        locks = weakref.WeakValueDictionary()
        _SESSION_LOCKS[loop] = locks
    lock = locks.get(session_id)
    if lock is None:
        lock = asyncio.Lock()
        locks[session_id] = lock
    return lock


def cancel_active_workflow(wf_id: str) -> None:
    """Cancel any in-flight workflow task and its active agent turns thread-safely."""
    with _ACTIVE_WF_LOCK:
        entry = _ACTIVE_WORKFLOW_TASKS.get(wf_id)
        turn_entries = list(_ACTIVE_WORKFLOW_TURNS.get(wf_id) or ())
    if turn_entries:
        try:
            from . import core
            for t_loop, tid in turn_entries:
                try:
                    t_loop.call_soon_threadsafe(core.cancel_turn, tid)
                except RuntimeError:
                    pass
        except Exception:
            pass
    if entry is not None:
        loop, task = entry
        if not task.done():
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass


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


MAX_WORKFLOW_STEPS = 100
MAX_WORKFLOW_STATE_BYTES = 256 * 1024
MAX_WORKFLOW_STEP_INPUT_BYTES = 64 * 1024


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
    if len(step_list) > MAX_WORKFLOW_STEPS:
        raise ValueError(f"workflow cannot exceed {MAX_WORKFLOW_STEPS} steps")
    state_json = json.dumps(state or {}, ensure_ascii=False)
    if len(state_json.encode("utf-8")) > MAX_WORKFLOW_STATE_BYTES:
        raise ValueError(f"workflow state exceeds {MAX_WORKFLOW_STATE_BYTES} bytes")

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
                state_json,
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
            inp_json = json.dumps(inp, ensure_ascii=False)
            if len(inp_json.encode("utf-8")) > MAX_WORKFLOW_STEP_INPUT_BYTES:
                raise ValueError(f"workflow step input exceeds {MAX_WORKFLOW_STEP_INPUT_BYTES} bytes")
            con.execute(
                "INSERT INTO workflow_steps(id, workflow_id, step_idx, name, status, input_json, output_json, attempts, max_attempts) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    st_id,
                    wf_id,
                    idx,
                    name,
                    "pending",
                    inp_json,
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
    cancel_active_workflow(wf_id)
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
    wf = await asyncio.to_thread(get_workflow, wf_id, owner=owner, allow_legacy=allow_legacy, include_all=include_all)
    if wf is None:
        return None
    if wf["status"] in TERMINAL_WORKFLOW_STATES:
        return wf

    if executor is None:
        def _reset_paused() -> dict[str, Any] | None:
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

        return await asyncio.to_thread(_reset_paused)

    def _acquire_running() -> bool:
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
                return int(cur.rowcount or 0) > 0
            except BaseException:
                if con.in_transaction:
                    con.rollback()
                raise

    acquired = await asyncio.to_thread(_acquire_running)
    if not acquired:
        return await asyncio.to_thread(get_workflow, wf_id, include_all=True)

    wf = await asyncio.to_thread(get_workflow, wf_id, include_all=True)
    assert wf is not None
    sem = asyncio.Semaphore(max(1, min(16, int(wf["max_concurrency"] or 3))))
    state_lock = asyncio.Lock()
    shared_state = copy.deepcopy(dict(wf.get("state") or {}))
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
                fresh = await asyncio.to_thread(get_workflow, wf_id, include_all=True)
                if fresh is None or fresh["status"] == "cancelled":
                    return False, "cancelled"
                attempts += 1
                t_start = time.time()
                started = await asyncio.to_thread(
                    _update_step_status,
                    step["id"],
                    status="running",
                    attempts=attempts,
                    started_at=t_start,
                    error="",
                )
                if not started:
                    return False, "cancelled"
                try:
                    async with state_lock:
                        before_snap = copy.deepcopy(shared_state)
                        step_state = copy.deepcopy(shared_state)
                    out = await executor(step, step_state)
                    t_end = time.time()
                    changed_items = {
                        k: copy.deepcopy(v)
                        for k, v in step_state.items()
                        if k not in before_snap or before_snap[k] != v
                    }
                    removed_keys = [k for k in before_snap.keys() if k not in step_state]
                    async with state_lock:
                        preview_state = copy.deepcopy(shared_state)
                        preview_state.update(changed_items)
                        for k in removed_keys:
                            preview_state.pop(k, None)
                        if len(json.dumps(preview_state, ensure_ascii=False).encode("utf-8")) > MAX_WORKFLOW_STATE_BYTES:
                            raise ValueError(f"workflow state exceeds {MAX_WORKFLOW_STATE_BYTES} bytes")
                    saved = await asyncio.to_thread(
                        _update_step_status,
                        step["id"],
                        status="completed",
                        attempts=attempts,
                        output=out if out is not None else {"ok": True},
                        finished_at=t_end,
                        error="",
                    )
                    if not saved:
                        return False, "cancelled"
                    async with state_lock:
                        shared_state.update(changed_items)
                        for k in removed_keys:
                            shared_state.pop(k, None)
                        snapshot_state = copy.deepcopy(shared_state)
                    await asyncio.to_thread(_set_workflow_status, wf_id, "running", error="", state=snapshot_state)
                    return True, ""
                except asyncio.CancelledError:
                    await asyncio.to_thread(
                        _update_step_status,
                        step["id"],
                        status="paused",
                        attempts=max(0, attempts - 1),
                        finished_at=time.time(),
                        error="cancelled",
                    )
                    raise
                except Exception as exc:  # noqa: BLE001 - durable checkpoint retries
                    last_err = f"{type(exc).__name__}: {exc}"
            await asyncio.to_thread(
                _update_step_status,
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
        cur_wf = await asyncio.to_thread(get_workflow, wf_id, include_all=True)
        if cur_wf and cur_wf["status"] == "running":
            async with state_lock:
                paused_state = copy.deepcopy(shared_state)
            await asyncio.to_thread(_set_workflow_status, wf_id, "paused", error="interrupted", state=paused_state)
        raise
    fresh_after = await asyncio.to_thread(get_workflow, wf_id, include_all=True)
    if fresh_after and fresh_after["status"] == "cancelled":
        return fresh_after

    failures = [err for ok_flag, err in results if not ok_flag]
    async with state_lock:
        final_state = copy.deepcopy(shared_state)
    if failures:
        await asyncio.to_thread(_set_workflow_status, wf_id, "failed", error=failures[0], state=final_state)
    else:
        await asyncio.to_thread(_set_workflow_status, wf_id, "completed", error="", state=final_state)
    return await asyncio.to_thread(get_workflow, wf_id, include_all=True)


def start_or_attach_resume(
    wf_id: str,
    executor: Callable[[dict[str, Any], dict[str, Any]], Awaitable[Any]],
    owner: str,
    *,
    allow_legacy: bool = False,
) -> asyncio.Task[dict[str, Any] | None]:
    """Run ``resume_workflow`` in a tracked task so HTTP disconnect does not abort execution."""
    loop = asyncio.get_running_loop()
    with _ACTIVE_WF_LOCK:
        existing = _ACTIVE_WORKFLOW_TASKS.get(wf_id)
        if existing is not None and existing[0] is loop and not existing[1].done():
            return existing[1]

        async def _runner() -> dict[str, Any] | None:
            try:
                return await resume_workflow(
                    wf_id,
                    executor=executor,
                    owner=owner,
                    allow_legacy=allow_legacy,
                )
            finally:
                with _ACTIVE_WF_LOCK:
                    cur = _ACTIVE_WORKFLOW_TASKS.get(wf_id)
                    if cur is not None and cur[1] is task:
                        _ACTIVE_WORKFLOW_TASKS.pop(wf_id, None)
                    _ACTIVE_WORKFLOW_TURNS.pop(wf_id, None)

        task = asyncio.create_task(_runner())

        def _consume_done(t: asyncio.Task[Any]) -> None:
            if t.cancelled():
                return
            try:
                t.exception()
            except Exception:
                pass

        task.add_done_callback(_consume_done)
        _ACTIVE_WORKFLOW_TASKS[wf_id] = (loop, task)
        return task


def make_default_executor(
    *,
    owner: str,
    admin_user: str,
    session_id: str = "",
    allow_legacy: bool = False,
    workflow_id: str = "",
) -> Callable[[dict[str, Any], dict[str, Any]], Awaitable[dict[str, Any]]]:
    """Build an owner-scoped default executor for durable workflow steps.

    Steps carrying a non-empty ``input.prompt`` run through ``core.run_turn`` under
    ``SUBAGENT_POOL`` with full RBAC/sandbox enforcement. Declarative steps without
    ``prompt`` complete with their recorded input payload (never calling raw tools).
    """
    eff_owner = (owner or "").strip()
    if not eff_owner:
        raise PermissionError("workflow step requires explicit owner")
    eff_admin = (admin_user or "").strip() or os.environ.get("MIYORI_USER", "miyori")
    base_sid = (session_id or "").strip()
    wf_key = (workflow_id or "").strip()

    async def _execute(step: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        step_name = str(step.get("name") or "step").strip() or "step"
        step_wf = str(step.get("workflow_id") or wf_key or "").strip()
        step_input = step.get("input") if isinstance(step.get("input"), dict) else {}
        prompt = str(step_input.get("prompt") or "").strip()
        if not prompt:
            out = {
                "ok": True,
                "step": step_name,
                "input": copy.deepcopy(dict(step_input)),
                "status": "completed",
            }
            state[f"step:{step_name}"] = out
            return out

        from . import core, ctx_index as ctx_index_mod

        eff_model = str(step_input.get("model") or "").strip() or None
        eff_sid = str(step_input.get("session_id") or base_sid or "").strip()
        if eff_sid:
            if not await asyncio.to_thread(store.get_session, eff_sid, owner=eff_owner, allow_legacy=allow_legacy):
                eff_sid = ""
        if not eff_sid:
            eff_sid = await asyncio.to_thread(
                store.new_session,
                eff_model or core.default_model(),
                title=f"Workflow: {step_name}"[:60],
                owner=eff_owner,
            )

        raw_perm = str(step_input.get("permission_mode") or "").strip().lower()
        if raw_perm in _INTERACTIVE_PERMISSION_MODES:
            perm_mode = "safe_read"
        elif raw_perm in ("auto", "no_shell", "safe_read"):
            perm_mode = raw_perm
        else:
            perm_mode = "auto"

        chunks: list[str] = []
        done_reply = ""
        fallback_reply = ""
        err_text = ""
        active_turn_entry: tuple[asyncio.AbstractEventLoop, str] | None = None
        run_loop = asyncio.get_running_loop()

        async def _emit(ev: dict[str, Any]) -> None:
            nonlocal done_reply, fallback_reply, err_text, active_turn_entry
            et = ev.get("type")
            if et == "turn" and ev.get("id") and step_wf:
                active_turn_entry = (run_loop, str(ev["id"]))
                with _ACTIVE_WF_LOCK:
                    _ACTIVE_WORKFLOW_TURNS.setdefault(step_wf, set()).add(active_turn_entry)
            elif et in ("assistant_delta", "delta") and ev.get("text"):
                chunks.append(str(ev["text"]))
            elif et == "tool":
                chunks.clear()
            elif et == "done" and ev.get("text"):
                done_reply = str(ev["text"])
            elif et == "assistant" and ev.get("text"):
                fallback_reply = str(ev["text"])
            elif et == "error" and ev.get("text"):
                err_text = str(ev["text"])

        sess_lock = _session_lock_for(eff_sid)
        async with sess_lock:
            async with SUBAGENT_POOL.acquire(label=f"wf:{step_name}"):
                tok = ctx_index_mod.set_ctx_scope(session_id=eff_sid, owner=eff_owner, allow_legacy=allow_legacy)
                try:
                    await core.run_turn(
                        eff_sid,
                        prompt,
                        _emit,
                        model=eff_model,
                        owner=eff_owner,
                        admin_user=eff_admin,
                        permission_mode=perm_mode,
                    )
                finally:
                    ctx_index_mod.reset_ctx_scope(tok)
                    if active_turn_entry and step_wf:
                        with _ACTIVE_WF_LOCK:
                            s = _ACTIVE_WORKFLOW_TURNS.get(step_wf)
                            if s is not None:
                                s.discard(active_turn_entry)
        if err_text:
            raise RuntimeError(err_text)
        reply = (done_reply or "".join(chunks) or fallback_reply).strip()
        out = {"ok": True, "step": step_name, "reply": reply, "session_id": eff_sid}
        state[f"step:{step_name}"] = out
        return out

    return _execute


async def default_temporal_step_handler(payload: dict[str, Any]) -> dict[str, Any]:
    """Production Temporal activity handler backed by ``make_default_executor``."""
    step_id = str(payload.get("id") or "").strip()
    wf_id = str(payload.get("workflow_id") or "").strip()
    owner = str(payload.get("owner") or "").strip()
    if not owner:
        raise PermissionError("workflow step requires explicit owner")
    admin_user = os.environ.get("MIYORI_USER", "miyori")
    allow_legacy = bool(owner == admin_user)
    session_id = str(payload.get("session_id") or "").strip()
    executor = make_default_executor(
        owner=owner,
        admin_user=admin_user,
        session_id=session_id,
        allow_legacy=allow_legacy,
        workflow_id=wf_id,
    )
    t_start = time.time()
    step_attempts = 1
    if step_id:
        def _verify_and_mark_running() -> tuple[bool, int]:
            with closing(_con()) as con:
                row = con.execute(
                    "SELECT s.workflow_id, s.attempts, s.status AS step_status, "
                    "w.owner AS wf_owner, w.status AS wf_status "
                    "FROM workflow_steps s JOIN workflows w ON w.id = s.workflow_id "
                    "WHERE s.id=?",
                    (step_id,),
                ).fetchone()
            if row is None:
                return False, 0
            if wf_id and str(row["workflow_id"]) != wf_id:
                raise PermissionError("step does not belong to workflow")
            row_owner = str(row["wf_owner"] or "")
            if row_owner != owner and not (allow_legacy and row_owner == ""):
                raise PermissionError("step owner mismatch")
            next_att = int(row["attempts"] or 0) + 1
            ok = _update_step_status(step_id, status="running", attempts=next_att, started_at=t_start, error="")
            return ok, next_att

        started, step_attempts = await asyncio.to_thread(_verify_and_mark_running)
        if not started:
            return {"ok": False, "cancelled": True, "error": "step already completed or workflow cancelled"}
    try:
        res = await executor(payload, {})
    except Exception as exc:  # noqa: BLE001
        if step_id:
            await asyncio.to_thread(
                _update_step_status,
                step_id,
                status="failed",
                attempts=step_attempts,
                finished_at=time.time(),
                error=f"{type(exc).__name__}: {exc}",
            )
        raise
    if step_id:
        saved = await asyncio.to_thread(
            _update_step_status,
            step_id,
            status="completed",
            attempts=step_attempts,
            output=res,
            finished_at=time.time(),
            error="",
        )
        if not saved:
            return {"ok": False, "cancelled": True, "error": "workflow cancelled during step"}
    return res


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
