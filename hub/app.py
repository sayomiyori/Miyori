"""Miyori hub: model board, live speed bench, service links.

Runs behind a LAN bind or a reverse proxy with HTTP Basic auth.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, closing, suppress
import hmac
import http.cookiejar
import ipaddress
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
import weakref

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

try:  # the model catalog is a sibling package, shared with the agent
    from models import api as models_api
    from models import registry
except ImportError:
    models_api = None  # type: ignore[assignment]
    registry = None  # type: ignore[assignment]

try:  # model checks: the board and `miyori-model test` share one module
    from . import model_tests
except ImportError:  # running as a script, outside the package
    import model_tests  # type: ignore[no-redef]

try:
    from agent.security import auth_limiter, check_csrf, is_local_url as _is_local_url, noop_cookie_jar as _noop_cookie_jar
except ImportError:  # running as a script from hub/, not as a module
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from agent.security import auth_limiter, check_csrf, is_local_url as _is_local_url, noop_cookie_jar as _noop_cookie_jar  # type: ignore[no-redef]
    except ImportError:
        from agent.security import auth_limiter, check_csrf  # type: ignore[no-redef]

        class _LocalNoopCookiePolicy(http.cookiejar.DefaultCookiePolicy):
            def set_ok(self, cookie, request) -> bool:
                return False

            def return_ok(self, cookie, request) -> bool:
                return False

        def _noop_cookie_jar() -> http.cookiejar.CookieJar:
            return http.cookiejar.CookieJar(policy=_LocalNoopCookiePolicy())

        def _is_local_url(url: str) -> bool:
            try:
                parts = urlsplit((url or "").strip())
            except ValueError:
                return False
            if parts.scheme.lower() not in ("http", "https"):
                return False
            host = (parts.hostname or "").strip().lower().rstrip(".")
            if host == "localhost" or host.endswith(".localhost"):
                return True
            try:
                addr = ipaddress.ip_address(host)
            except ValueError:
                return False
            if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
                addr = addr.ipv4_mapped
            return bool(addr.is_loopback or (addr.is_private and not addr.is_link_local))

ROOT = Path(os.environ.get("MIYORI_ROOT", Path.home() / "miyori"))
HUB = Path(os.environ.get("MIYORI_HUB_DIR", ROOT / "hub"))
DB = Path(os.environ.get("MIYORI_BENCH_DB", HUB / "bench.sqlite"))
USER = os.environ.get("MIYORI_USER", "miyori")
PASS = os.environ.get("MIYORI_PASS", "")
HUB_SCHEMA_VERSION = 1
_DB_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()
_BENCH_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
_ORIG_ASYNC_CLIENT = httpx.AsyncClient
_HTTP_CLIENTS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[bool, str], httpx.AsyncClient]
] = weakref.WeakKeyDictionary()


@asynccontextmanager
async def _http_client(base: str, kind: str = "probe"):
    trust_env = not _is_local_url(base)
    timeout: float | httpx.Timeout = 4.0 if kind == "probe" else httpx.Timeout(10, read=240)
    if httpx.AsyncClient is not _ORIG_ASYNC_CLIENT:
        async with httpx.AsyncClient(timeout=timeout, trust_env=trust_env) as cli:
            yield cli
        return
    loop = asyncio.get_running_loop()
    pool = _HTTP_CLIENTS.get(loop)
    if pool is None:
        pool = {}
        _HTTP_CLIENTS[loop] = pool
    key = (trust_env, kind)
    cli = pool.get(key)
    if cli is None or cli.is_closed:
        cli = _ORIG_ASYNC_CLIENT(
            timeout=timeout,
            trust_env=trust_env,
            cookies=_noop_cookie_jar(),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
        )
        pool[key] = cli
    yield cli


async def shutdown_http_clients() -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    pool = _HTTP_CLIENTS.pop(loop, None)
    if not pool:
        return
    for cli in list(pool.values()):
        with suppress(Exception):
            await cli.aclose()


def _bench_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _BENCH_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _BENCH_LOCKS[loop] = lock
    return lock

# Targets are declared, never discovered: a board that benchmarks whatever it
# finds will happily hammer a production model. The list comes from
# MIYORI_HUB_TARGETS (JSON file or inline JSON), with a single local default.
DEFAULT_TARGETS = [
    {
        "id": "seppia",
        "title": "Seppia GPU 0",
        "kind": "seppia",
        "base": os.environ.get("MIYORI_MODEL_BASE", "http://127.0.0.1:8003"),
        "model": os.environ.get("MIYORI_MODEL_NAME", "qwen4-35b-a3b"),
        "note": "primary chat & agent engine",
        "bench": True,
    },
]


def _load_targets() -> list[dict]:
    raw = os.environ.get("MIYORI_HUB_TARGETS", "").strip()
    if not raw:
        return DEFAULT_TARGETS
    try:
        if raw.lstrip().startswith("["):
            data = json.loads(raw)
        else:
            data = json.loads(Path(raw).read_text(encoding="utf-8"))
        return [t for t in data if isinstance(t, dict) and t.get("id") and t.get("base")]
    except (OSError, ValueError):
        return DEFAULT_TARGETS


TARGETS = _load_targets()

LINKS = [
    {"title": "Chat", "url": "/", "note": "web chat frontend"},
    {"title": "Agent", "url": "/agent/", "note": "terminal, files, browser, MCP"},
]

BENCH_PROMPT = (
    "Write a Python function that reads a text file line by line, skips empty "
    "lines and returns a list of (line number, text) tuples. Add I/O error "
    "handling and a docstring."
)

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    try:
        yield
    finally:
        await shutdown_http_clients()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
security = HTTPBasic(auto_error=False)


@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), payment=(), usb=()")
    if (request.url.path or "").startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def auth(request: Request, cred: HTTPBasicCredentials | None = Depends(security)) -> str:
    if not PASS:
        raise HTTPException(503, "hub password not configured")
    if cred is None:
        raise HTTPException(401, "auth required", headers={"WWW-Authenticate": "Basic"})
    auth_limiter.check(request, cred.username)
    ok_user = hmac.compare_digest(cred.username.encode(), USER.encode())
    ok_pass = hmac.compare_digest(cred.password.encode(), PASS.encode())
    if not (ok_user and ok_pass):
        auth_limiter.record_failure(request, cred.username)
        raise HTTPException(401, "bad credentials", headers={"WWW-Authenticate": "Basic"})
    auth_limiter.record_success(request, cred.username)
    check_csrf(request)
    return cred.username


def db() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    db_key = str(DB.resolve())
    if os.name != "nt" and not DB.exists():
        try:
            fd = os.open(str(DB), os.O_CREAT | os.O_WRONLY, 0o600)
            os.close(fd)
        except OSError:
            pass
    con = sqlite3.connect(DB, timeout=10)
    try:
        con.execute("PRAGMA busy_timeout=10000")
        con.execute("PRAGMA journal_size_limit=16777216")
        need_init = db_key not in _INITIALIZED_DBS
        if not need_init:
            ver = int(con.execute("PRAGMA user_version").fetchone()[0] or 0)
            need_init = ver < HUB_SCHEMA_VERSION
        if need_init:
            with _DB_LOCK:
                still_need = db_key not in _INITIALIZED_DBS
                if not still_need:
                    ver2 = int(con.execute("PRAGMA user_version").fetchone()[0] or 0)
                    still_need = ver2 < HUB_SCHEMA_VERSION
                if still_need:
                    con.execute("PRAGMA journal_mode=WAL")
                    con.execute(
                        """CREATE TABLE IF NOT EXISTS runs(
                            ts REAL, target TEXT, model TEXT, prompt_tps REAL, gen_tps REAL,
                            ttft_ms REAL, gen_tokens INTEGER, ok INTEGER, err TEXT)"""
                    )
                    con.execute(
                        """CREATE TABLE IF NOT EXISTS tests(
                            ts REAL, model TEXT, test TEXT, ok INTEGER, wall_s REAL,
                            ttft_ms REAL, gen_tps REAL, detail TEXT, answer TEXT)"""
                    )
                    con.execute("CREATE INDEX IF NOT EXISTS runs_target_ts ON runs(target, ts DESC)")
                    con.execute("CREATE INDEX IF NOT EXISTS tests_model_ts ON tests(model, ts DESC)")
                    con.execute(f"PRAGMA user_version = {HUB_SCHEMA_VERSION}")
                    con.commit()
                    _INITIALIZED_DBS.add(db_key)
                if os.name != "nt":
                    for cand in (DB, Path(f"{DB}-wal"), Path(f"{DB}-shm")):
                        if cand.exists():
                            try:
                                os.chmod(cand, 0o600)
                            except OSError:
                                pass
        return con
    except Exception:
        con.close()
        raise


def gpu() -> list[dict]:
    if registry is not None:
        source = registry.gpus()
    else:
        from models import gpu_info

        source = gpu_info.query_nvidia_gpus(timeout=5.0, extended=False, runner=subprocess.run)
    return [
        {
            "index": str(g["index"]),
            "name": g["name"],
            "used": str(g["used_mib"]),
            "total": str(g["total_mib"]),
            "util": str(g["util"]),
        }
        for g in source
    ]


def _target_headers(target: dict) -> dict[str, str]:
    token_env = target.get("api_key_env")
    token = os.environ.get(token_env, "") if token_env else ""
    return {"Authorization": f"Bearer {token}"} if token else {}


def _last_run_row(target_id: str) -> tuple | None:
    with closing(db()) as con:
        return con.execute(
            "select ts, prompt_tps, gen_tps, ttft_ms, gen_tokens, ok from runs "
            "where target=? and ok=1 order by ts desc limit 1", (target_id,)
        ).fetchone()


def _store_bench_run(
    target_id: str,
    model_name: str,
    prompt_tps: float | None,
    gen_tps: float | None,
    ttft: float | None,
    gen_tokens: int,
    err: str,
) -> None:
    with closing(db()) as con:
        con.execute(
            "insert into runs values(?,?,?,?,?,?,?,?,?)",
            (time.time(), target_id, model_name, prompt_tps, gen_tps,
             ttft, gen_tokens, 0 if err else 1, err or None),
        )
        con.execute(
            "delete from runs where target=? and rowid not in ("
            "  select rowid from runs where target=? order by ts desc, rowid desc limit 500"
            ")",
            (target_id, target_id),
        )
        con.commit()


async def probe(target: dict) -> dict:
    info = {"id": target["id"], "title": target.get("title", target["id"]),
            "kind": target.get("kind", "custom"), "model": target.get("model", ""),
            "note": target.get("note", ""), "online": False, "models": [],
            "bench": bool(target.get("bench"))}
    headers = _target_headers(target)
    base = str(target["base"]).rstrip("/")
    try:
        async with _http_client(base, "probe") as cli:
            r = await cli.get(f"{base}/v1/models", headers=headers)
            if r.status_code == 200:
                payload = r.json()
                rows = payload.get("data") if isinstance(payload, dict) else None
                if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
                    names = [row.get("id") or row.get("name") for row in rows]
                    if all(isinstance(name, str) and name.strip() for name in names):
                        info["models"] = names
                        info["online"] = True
            if target.get("kind") == "llama.cpp":
                p = await cli.get(f"{base}/props", headers=headers)
                if p.status_code == 200:
                    props = p.json()
                    if isinstance(props, dict):
                        gen = props.get("default_generation_settings")
                        if isinstance(gen, dict):
                            info["ctx"] = gen.get("n_ctx")
                        info["model_path"] = props.get("model_path", "")
                        info["slots"] = props.get("total_slots")
    except (httpx.HTTPError, ValueError):
        pass
    row = await asyncio.to_thread(_last_run_row, target["id"])
    if row:
        info["last"] = {"ts": row[0], "prompt_tps": row[1], "gen_tps": row[2],
                        "ttft_ms": row[3], "gen_tokens": row[4]}
    return info


class _BenchHttpError(RuntimeError):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body}")
        self.status = status


async def bench(target: dict) -> dict:
    model_name = str(target.get("model") or "").strip()
    headers = _target_headers(target)
    base = str(target["base"]).rstrip("/")
    started = time.perf_counter()
    ttft = None
    chunks = 0
    text = 0
    prompt_tps = None
    predicted_tps = None
    usage: dict = {}
    err = ""
    if not model_name:
        err = "target has no model configured"
    else:
        payload: dict = {
            "model": model_name,
            "messages": [{"role": "user", "content": BENCH_PROMPT}],
            "max_tokens": 160,
            "temperature": 0.0,
            "stream": True,
            "stream_options": {"include_usage": True},
            "chat_template_kwargs": {"enable_thinking": False},
        }

        async def _stream_once(req_payload: dict) -> None:
            nonlocal ttft, chunks, text, prompt_tps, predicted_tps, usage
            async with _http_client(base, "bench") as cli:
                async with cli.stream("POST", f"{base}/v1/chat/completions",
                                      json=req_payload, headers=headers) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread())[:200].decode("utf-8", "replace")
                        raise _BenchHttpError(resp.status_code, body)
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            obj = json.loads(data)
                        except ValueError:
                            continue
                        if not isinstance(obj, dict):
                            continue
                        tim = obj.get("timings") or {}
                        if isinstance(tim, dict):
                            if tim.get("prompt_per_second"):
                                prompt_tps = round(float(tim["prompt_per_second"]), 2)
                            if tim.get("predicted_per_second"):
                                predicted_tps = round(float(tim["predicted_per_second"]), 2)
                        if isinstance(obj.get("usage"), dict) and obj["usage"]:
                            usage = obj["usage"]
                        for ch in model_tests.stream_choices(obj):
                            d = ch.get("delta") or {}
                            piece = (d.get("content") or "") + (d.get("reasoning_content") or "")
                            if piece:
                                if ttft is None:
                                    ttft = (time.perf_counter() - started) * 1000
                                text += len(piece)
                                chunks += 1
                    if not text:
                        raise RuntimeError("empty model stream")

        try:
            try:
                await _stream_once(payload)
            except _BenchHttpError as exc:
                if exc.status != 400:
                    raise
                payload.pop("chat_template_kwargs", None)
                payload.pop("stream_options", None)
                started = time.perf_counter()
                ttft = None
                chunks = 0
                text = 0
                prompt_tps = None
                predicted_tps = None
                usage = {}
                await _stream_once(payload)
        except (httpx.HTTPError, RuntimeError, ValueError, TypeError, OverflowError) as exc:
            err = f"{type(exc).__name__}: {exc}"[:300]
    elapsed = time.perf_counter() - started
    try:
        comp_tokens = int(usage.get("completion_tokens") or 0)
    except (TypeError, ValueError):
        comp_tokens = 0
    gen_tokens = comp_tokens if comp_tokens > 0 else chunks
    if predicted_tps and predicted_tps > 0:
        gen_tps = predicted_tps
    elif gen_tokens and elapsed > 0:
        if ttft and elapsed > (ttft / 1000):
            gen_tps = round(gen_tokens / (elapsed - ttft / 1000), 2)
        else:
            gen_tps = round(gen_tokens / elapsed, 2)
    else:
        gen_tps = None
    await asyncio.to_thread(
        _store_bench_run, target["id"], model_name, prompt_tps, gen_tps, ttft, gen_tokens, err
    )
    return {"target": target["id"], "ok": not err, "error": err, "prompt_tps": prompt_tps,
            "gen_tps": gen_tps, "ttft_ms": round(ttft, 1) if ttft else None,
            "gen_tokens": gen_tokens, "chars": text, "wall_s": round(elapsed, 2)}


def history(target_id: str, limit: int = 12) -> list[dict]:
    with closing(db()) as con:
        rows = con.execute(
            "select ts, prompt_tps, gen_tps, ttft_ms, gen_tokens, ok from runs "
            "where target=? order by ts desc limit ?", (target_id, limit)
        ).fetchall()
    return [{"ts": r[0], "prompt_tps": r[1], "gen_tps": r[2],
             "ttft_ms": r[3], "gen_tokens": r[4], "ok": bool(r[5])} for r in rows]


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "ts": time.time()}


@app.get("/api/state")
async def api_state(_: str = Depends(auth)) -> JSONResponse:
    cards, gpu_rows = await asyncio.gather(
        asyncio.gather(*(probe(t) for t in TARGETS)),
        asyncio.to_thread(gpu),
    )
    return JSONResponse({"cards": list(cards), "gpu": gpu_rows, "links": LINKS,
                         "workspace": {}, "ts": time.time()})


@app.post("/api/bench/{target_id}")
async def api_bench(target_id: str, _: str = Depends(auth)) -> JSONResponse:
    target = next((t for t in TARGETS if t["id"] == target_id), None)
    if target is None or not bool(target.get("bench")):
        raise HTTPException(404, "unknown target")
    if not str(target.get("model") or "").strip():
        raise HTTPException(400, "target has no model configured")
    async with _bench_lock():
        return JSONResponse(await bench(target))


@app.post("/api/bench")
async def api_bench_all(_: str = Depends(auth)) -> JSONResponse:
    async with _bench_lock():
        out = []
        for t in TARGETS:
            if t.get("bench") and str(t.get("model") or "").strip():
                out.append(await bench(t))
        return JSONResponse({"runs": out})


def test_runs(model: str, limit: int = 200) -> dict:
    """Last result per test, so the panel survives a reload."""
    lim = max(1, min(1000, int(limit or 200)))
    with closing(db()) as con:
        rows = con.execute(
            "select ts, test, ok, wall_s, ttft_ms, gen_tps, detail, answer from ("
            "  select ts, test, ok, wall_s, ttft_ms, gen_tps, detail, answer, "
            "         row_number() over (partition by test order by ts desc, rowid desc) as rn "
            "  from tests where model=?"
            ") where rn = 1 order by ts desc limit ?",
            (model, lim),
        ).fetchall()
    return {
        name: {"ts": ts, "ok": bool(ok), "wall_s": wall,
               "ttft_ms": ttft, "gen_tps": gts,
               "detail": detail, "answer": answer}
        for ts, name, ok, wall, ttft, gts, detail, answer in rows
    }


def store_tests(model: str, results: list[dict]) -> None:
    with closing(db()) as con:
        con.executemany(
            "insert into tests values(?,?,?,?,?,?,?,?,?)",
            [(time.time(), model, r.get("id"), 1 if r.get("ok") else 0,
              r.get("wall_s"), r.get("ttft_ms"), r.get("gen_tps"),
              (r.get("detail") or "")[:500], (r.get("answer") or "")[:1200])
             for r in results],
        )
        test_ids = sorted({str(r.get("id") or "") for r in results if r.get("id")})
        for tid in test_ids:
            con.execute(
                "delete from tests where model=? and test=? and rowid not in ("
                "  select rowid from tests where model=? and test=? order by ts desc, rowid desc limit 20"
                ")",
                (model, tid, model, tid),
            )
        con.commit()


class TestsIn(BaseModel):
    model: str
    tests: list[str] = []


def _test_target(model: str) -> tuple[str, str, bool, str]:
    """profile id -> (API model name, base url, online, token)."""
    if registry is None:
        raise HTTPException(503, "model catalog is not installed")
    profs = registry.profiles()
    if model not in profs:
        raise HTTPException(404, f"no such profile: {model}")
    prof = profs[model]
    api_model = str(prof.get("alias") or prof.get("served_name") or model)
    return api_model, registry.base_for(model), registry.online(model), registry.token_for(model)


@app.get("/api/tests")
async def api_tests(model: str = "", _: str = Depends(auth)) -> JSONResponse:
    if registry is None:
        raise HTTPException(503, "model catalog is not installed")
    profs = await asyncio.to_thread(registry.profiles)
    name = model or next(iter(profs), "")
    if name not in profs:
        raise HTTPException(404, f"no such profile: {name}")
    base, is_on, last_runs = await asyncio.to_thread(
        lambda: (registry.base_for(name), registry.online(name), test_runs(name))
    )
    return JSONResponse({"model": name, "base": base,
                         "online": is_on,
                         "catalog": model_tests.catalog(), "last": last_runs})


@app.post("/api/tests/run")
async def api_tests_run(body: TestsIn, _: str = Depends(auth)) -> JSONResponse:
    api_model, base, online, token = await asyncio.to_thread(_test_target, body.model)
    known = {t["id"] for t in model_tests.catalog()}
    bad = [t for t in body.tests if t not in known]
    if bad:
        raise HTTPException(400, f"unknown tests: {', '.join(bad)}")
    if not online:
        raise HTTPException(409, f"{body.model} is not running - miyori-model start {body.model}")
    async with _bench_lock():
        out = await model_tests.run(base, api_model, body.tests or None, token=token)
        out["model"] = body.model
        await asyncio.to_thread(store_tests, body.model, out["results"])
    return JSONResponse(out)


if models_api is not None:
    app.include_router(models_api.router, dependencies=[Depends(auth)])


def embed_state(payload: str) -> str:
    """Escape a JSON payload for a <script> block without changing its meaning."""
    return (
        payload.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


@app.get("/")
async def index(_: str = Depends(auth)) -> HTMLResponse:
    hist, gpu_rows = await asyncio.to_thread(
        lambda: ({t["id"]: history(t["id"]) for t in TARGETS}, gpu())
    )
    payload = json.dumps({"cards": [], "gpu": gpu_rows, "links": LINKS,
                          "workspace": {}, "hist": hist}, ensure_ascii=False)
    return HTMLResponse(PAGE.replace("__STATE__", embed_state(payload)))


@app.get("/app.css")
async def css() -> HTMLResponse:
    path = Path(__file__).with_name("style.css")
    body = path.read_text(encoding="utf-8") if path.is_file() else ""
    return HTMLResponse(body, media_type="text/css")


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<base href="/hub/">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Miyori - models</title><link rel="stylesheet" href="app.css"></head>
<body>
<a class="skip-link" href="#main-content">Skip to main content</a>
<header>
  <div class="brand"><span class="logo">MI</span> Miyori <b>hub</b></div>
  <div class="sub">models, GPUs, benchmarks - self-hosted</div>
  <nav aria-label="Primary navigation"><a href="/hub/">board</a><a href="/agent/">agent</a><a href="/">chat</a></nav>
</header>
<main id="main-content" tabindex="-1">
<section class="panel">
  <div class="phead"><h2>Models and GPUs</h2>
    <div class="tools"><button id="checkbtn" class="ghost">check catalog</button>
    <button id="refresh" class="ghost">refresh</button><span id="mmsg" class="dim"></span></div></div>
  <div id="gpus" class="gpus"></div>
  <div id="roles" class="roles"></div>
  <div id="models" class="mgrid"></div>
  <div class="addrow"><button id="addmodel" class="ghost">+ new profile</button><span id="checkmsg" class="dim"></span></div>
</section>
<section class="panel"><h2>Speed</h2>
<div class="row"><button id="bench">Benchmark all</button><span id="benchmsg" class="dim"></span></div>
<div id="hist" class="hist"></div></section>
<section class="panel">
  <div class="phead"><h2>Model tests</h2>
    <div class="tools">
      <select id="testmodel" aria-label="Model under test"></select>
      <button id="runall" class="primary">run all</button>
      <span id="tmsg" class="dim"></span>
    </div></div>
  <div id="tsum" class="tsum"></div>
  <div id="tests" class="tgrid"></div>
</section>
<section class="panel"><h2>Entry points</h2><div id="links" class="links"></div></section>
</main>
<footer>harness: llama.cpp / vLLM · model catalog · agent daemon</footer>
<script>
const S = __STATE__;
const $ = (x) => document.getElementById(x);
const esc = (v) => String(v == null ? '' : v).replace(/[&<>"]/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let M = null;

async function call(path, body, method){
  const opt = {method: method || 'POST', headers: {'Content-Type': 'application/json', 'X-Miyori-Request': '1'}};
  if (body !== undefined) opt.body = JSON.stringify(body);
  const r = await fetch(path, opt);
  let d = {};
  try { d = await r.json(); } catch(e){}
  if (!r.ok) throw new Error(d.detail || ('HTTP ' + r.status));
  return d;
}

function mmsg(text, bad){
  const el = $('mmsg');
  el.textContent = text || '';
  el.classList.toggle('bad', !!bad);
}

const dirtyModelIds = new Set();
let rolesDirty = false;
function isEditingIn(root){
  const a = document.activeElement;
  return Boolean(a && root && root.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName));
}
function activeCardId(){
  const a = document.activeElement;
  const card = a && a.closest ? a.closest('.mcard[data-id]') : null;
  return card ? card.getAttribute('data-id') : null;
}
['input', 'change'].forEach(ev => {
  $('models').addEventListener(ev, (e) => {
    const card = e.target && e.target.closest ? e.target.closest('.mcard[data-id]') : null;
    if (card) dirtyModelIds.add(card.getAttribute('data-id'));
  });
  $('roles').addEventListener(ev, () => { rolesDirty = true; });
});

async function loadModels(opts){
  const o = typeof opts === 'boolean' ? {fromTimer: opts} : (opts || {});
  const fromTimer = Boolean(o.fromTimer);
  const forceAll = Boolean(o.forceAll);
  try {
    M = await call('api/models', undefined, 'GET');
    if (forceAll) {
      dirtyModelIds.clear();
      rolesDirty = false;
    } else {
      if (o.clearCardId) dirtyModelIds.delete(o.clearCardId);
      if (o.clearRoles) rolesDirty = false;
    }
    renderSwitch({preserveDirty: !forceAll, forceRoles: Boolean(forceAll || o.clearRoles)});
    syncTestModels(); loadTestState();
    if (forceAll && !fromTimer) mmsg('');
  }
  catch(e){
    if (!fromTimer) $('models').innerHTML = '<div class="dim">catalog is not answering: '+esc(e.message||e)+'</div>';
  }
}

function gpuName(i){
  const g = (M.gpu||[]).find(x => x.index === i);
  return g ? g.name.replace('NVIDIA ','') : 'GPU ' + i;
}

function renderSwitch(opts){
  if (!M) return;
  const preserveDirty = Boolean(opts && opts.preserveDirty);
  const forceRoles = Boolean(opts && opts.forceRoles);
  renderGpus();
  if (forceRoles || !preserveDirty || (!rolesDirty && !isEditingIn($('roles')))) renderRoles();
  renderProfiles(preserveDirty);
}

function renderGpus(){
  $('gpus').innerHTML = (M.gpu||[]).map(g => {
    const pinned = (M.models||[]).filter(m => (m.gpus||[]).includes(g.index));
    const pct = g.total_mib > 0 ? Math.max(0, Math.min(100, Math.round(g.used_mib / g.total_mib * 100))) : 0;
    return `<div class="gpucard">
      <div class="gttl"><b>GPU ${g.index}</b> ${esc(gpuName(g.index))} <span class="chip ${pct>5?'ok':''}">${pct}%</span></div>
      <div class="bar"><i style="width:${pct}%"></i></div>
      <div class="ginfo">${g.used_mib} / ${g.total_mib} MiB · ${g.util}% · ${g.temp}°C</div>
      <div class="gpins">${pinned.map(m => `<span class="pin ${m.online?'on':''}">${esc(m.label)}</span>`).join('') || '<span class="dim">none</span>'}</div>
    </div>`;
  }).join('') || '<div class="dim">nvidia-smi is not available</div>';
}

function modelOptions(current){
  return (M.models||[]).map(m =>
    `<option value="${esc(m.id)}"${m.id===current?' selected':''}>${esc(m.label)}${(m.gpus||[]).length?' · GPU '+esc(m.gpus.join(',')):''}${m.online?' ●':''}</option>`).join('');
}

function renderRoles(){
  const rows = Object.entries(M.roles||{}).map(([role, model]) =>
    `<div class="rrow"><b>${esc(role)}</b>
      <select data-role="${esc(role)}" aria-label="Model for role ${esc(role)}">${modelOptions(model)}</select>
      <button class="primary" data-goswitch="${esc(role)}">switch</button></div>`).join('') || '';
  $('roles').innerHTML = rows + `
    <div class="rrow"><b>＋</b>
      <input id="newrole" aria-label="New role name" placeholder="role name">
      <select id="newrolemodel" aria-label="Model for new role">${modelOptions('')}</select>
      <button class="ghost" id="addrole">add</button></div>`;

  document.querySelectorAll('button[data-goswitch]').forEach(btn => {
    btn.onclick = async () => {
      const role = btn.getAttribute('data-goswitch');
      const sel = [...document.querySelectorAll('select[data-role]')].find(s => s.getAttribute('data-role') === role);
      const model = sel ? sel.value : '';
      btn.disabled = true;
      mmsg(role + ': starting ' + model + '…');
      try {
        const d = await call('api/models/switch', {role, model, start: true});
        mmsg(role + ': ' + model + ' · GPU ' + (d.gpus||[]).join(',') + ' · port ' + d.port +
          (d.evicted && d.evicted.length ? ' · evicted: ' + d.evicted.join(', ') : ''));
      } catch(e){ mmsg('error: ' + (e.message||e), true); }
      btn.disabled = false;
      loadModels({clearRoles: true});
    };
  });
  $('addrole').onclick = async () => {
    const role = $('newrole').value.trim(), model = $('newrolemodel').value;
    if (!role) return mmsg('role name is empty', true);
    try { await call('api/models/role', {role, model}); mmsg('role ' + role + ': ' + model); }
    catch(e){ return mmsg('error: ' + (e.message||e), true); }
    loadModels({clearRoles: true});
  };
}

function formatArgs(arr){
  return (arr || []).map(raw => {
    const s = String(raw == null ? '' : raw);
    if (!s || /[\\s"'\\\\]/.test(s)){
      return '"' + s.replace(/\\\\/g, '\\\\\\\\').replace(/"/g, '\\\\"') + '"';
    }
    return s;
  }).join(' ');
}

function parseArgs(raw){
  const out = [];
  let cur = '';
  let quote = null;
  let hasTok = false;
  for (let i = 0; i < raw.length; i++){
    const ch = raw[i];
    if (quote){
      if (ch === '\\\\' && quote === '"' && i + 1 < raw.length){
        cur += raw[++i];
      } else if (ch === quote){
        quote = null;
      } else {
        cur += ch;
      }
      hasTok = true;
    } else if (ch === '"' || ch === "'"){
      quote = ch;
      hasTok = true;
    } else if (/\\s/.test(ch)){
      if (hasTok){ out.push(cur); cur = ''; hasTok = false; }
    } else {
      cur += ch;
      hasTok = true;
    }
  }
  if (hasTok) out.push(cur);
  return out;
}

function collectCard(card, m){
  const int = (v, dflt) => { const n = parseInt(v, 10); return isNaN(n) ? dflt : n; };
  const spec = {
    label: card.querySelector('.f-label').value.trim() || m.id,
    backend: m.backend,
    note: card.querySelector('.f-note').value,
  };
  if (m.backend !== 'external'){
    spec.port = int(card.querySelector('.f-port').value, m.port || 0);
    spec.n_ctx = card.querySelector('.f-ctx').value === '' ? null : int(card.querySelector('.f-ctx').value, m.n_ctx);
    const ngl = card.querySelector('.f-ngl');
    if (ngl) spec.n_gpu_layers = ngl.value === '' ? null : int(ngl.value, m.n_gpu_layers);
    spec.vram_mib = int(card.querySelector('.f-vram').value, 0);
    const ts = card.querySelector('.f-tsplit');
    if (ts) spec.tensor_split = ts.value.trim() || null;
    const kv = card.querySelector('.f-kvoff');
    if (kv) spec.kv_offload = kv.checked;
    spec.autostart = card.querySelector('.f-auto').checked;
    const isCommand = m.backend === 'command';
    if (!isCommand){
      const pathEl = card.querySelector('.f-path');
      if (pathEl){
        const pval = pathEl.value.trim();
        if (pval) spec.model_path = pval;
        else if (m.backend === 'seppia') spec.model_path = null;
      }
      const cwdEl = card.querySelector('.f-cwd');
      if (cwdEl && cwdEl.value.trim()) spec.cwd = cwdEl.value.trim();
      spec.args = parseArgs(card.querySelector('.f-args').value.trim());
    }
    const mm = card.querySelector('.f-mmproj');
    if (mm) spec.mmproj = mm.value.trim();
    if ((M && M.gpu || []).length === 0){
      spec.gpus = Array.isArray(m.gpus) ? m.gpus.slice() : [];
    } else {
      spec.gpus = [...card.querySelectorAll('input[data-gpu]:checked')].map(x => parseInt(x.dataset.gpu, 10));
    }
    if (m.subcmd) spec.subcmd = m.subcmd;
  } else {
    spec.base = card.querySelector('.f-base').value.trim();
    spec.token_env = card.querySelector('.f-token').value.trim();
    spec.gpus = m.gpus || [];
    spec.vram_mib = m.vram_mib || 0;
  }
  return spec;
}

function renderProfileCardHtml(m){
  const status = m.online ? '<span class="chip ok">online</span>'
    : (m.running ? '<span class="chip warn">alive</span>' : '<span class="chip off">stopped</span>');
  const rolesChips = (m.roles||[]).map(r => `<span class="pin on">${esc(r)}</span>`).join('')
    || '<span class="dim">no role bound</span>';
  const excludedGpus = new Set((M.excluded_gpus || (M.policy && M.policy.excluded_gpus) || [1]).map(Number));
  const gpuBoxes = (M.gpu||[]).map(g => {
    const idx = Number(g.index);
    const locked = excludedGpus.has(idx);
    return `<label class="gbox"${locked?' title="Excluded by policy (ADR-0009)"':''}><input type="checkbox" data-gpu="${esc(g.index)}" ${!locked && (m.gpus||[]).includes(g.index)?'checked':''}${locked?' disabled':''}> GPU ${esc(g.index)}${locked?' (locked)':''}</label>`;
  }).join('')
    || '<span class="dim">no GPUs declared</span>';
  const isExternal = m.backend === 'external';
  const isLlama = m.backend === 'llamacpp';
  const isSeppia = m.backend === 'seppia';
  const isCommand = m.backend === 'command';
  const existsWarn = (isLlama || m.backend === 'vllm' || isCommand) && m.model_exists === false ? '<span class="bad">model file missing</span>' : '';
  return `<article class="mcard ${m.online?'on':(m.running?'load':'off')}" data-id="${esc(m.id)}">
    <div class="mttl"><div class="mtop"><input class="f-label" aria-label="Display label for ${esc(m.id)}" value="${esc(m.label)}">${status}</div>
      <div class="mid">${esc(m.id)} · ${esc(m.backend)} ${existsWarn}</div></div>
    ${!isExternal ? `
      <div class="frow"><span class="flab">GPUs</span>${gpuBoxes}</div>
      <div class="fgrid">
        <label>port<input class="f-port" type="number" value="${esc(m.port||'')}"></label>
        <label>context<input class="f-ctx" type="number" value="${esc(m.n_ctx||'')}"></label>
        ${isLlama ? `<label>GPU layers<input class="f-ngl" value="${esc(m.n_gpu_layers==null?'':m.n_gpu_layers)}" placeholder="empty = auto (--fit)"></label>` : ''}
        <label>VRAM, MiB<input class="f-vram" type="number" value="${esc(m.vram_mib||0)}"></label>
      </div>
      ${isLlama ? `
      <div class="fgrid">
        <label>tensor-split<input class="f-tsplit" value="${esc(m.tensor_split||'')}" placeholder="e.g. 3,1 - card shares"></label>
        <label class="chkbox"><input type="checkbox" class="f-kvoff" ${m.kv_offload!==false?'checked':''}> KV cache in VRAM</label>
      </div>
      <div class="hint">context: 16-32k fits one card · 100k+ needs both cards (leave GPU layers empty for --fit) or uncheck "KV cache in VRAM" to keep the cache in RAM · after editing: save then restart</div>` : ''}
      ${isSeppia ? `<label class="wide">weights dir (cwd)<input class="f-cwd" value="${esc(m.cwd||'')}" spellcheck="false"></label>` : ''}
      <label class="wide">model file${isSeppia ? ' (optional)' : ''}<input class="f-path" value="${esc(m.model_path||'')}" spellcheck="false"${isCommand ? ' readonly disabled title="Locked on disk for command backend"' : ''}></label>
      ${(isLlama || isSeppia) ? `<label class="wide">mmproj<input class="f-mmproj" value="${esc(m.mmproj||'')}" spellcheck="false"></label>` : ''}
      <div class="frow"><span class="flab">flags</span><textarea class="f-args" aria-label="Launch flags for ${esc(m.id)}" rows="2" spellcheck="false"${isCommand ? ' readonly disabled title="Locked on disk for command backend"' : ''}>${esc(formatArgs(m.args||[]))}</textarea></div>
      <label class="chk"><input type="checkbox" class="f-auto" ${m.autostart?'checked':''}> start with the server</label>
    ` : `
      <div class="frow"><span class="flab">GPUs</span>${(m.gpus||[]).length
        ? (m.gpus||[]).map(g=>`<span class="pin">GPU ${esc(g)}</span>`).join('')
        : '<span class="dim">—</span>'}</div>
      <div class="fgrid">
        <label class="wide">base<input class="f-base" value="${esc(m.base||'')}" spellcheck="false"></label>
        <label>token_env<input class="f-token" value="${esc(m.token_env||'')}" spellcheck="false"></label>
      </div>`}
    <label class="wide">note<input class="f-note" value="${esc(m.note||'')}"></label>
    <div class="mroles">${rolesChips}</div>
    <div class="mbtns">
      <button class="primary" data-save="${esc(m.id)}">save</button>
      ${!isExternal ? ((m.running || m.online)
        ? `<button class="ghost" data-restart="${esc(m.id)}">restart</button>
           <button class="ghost" data-stop="${esc(m.id)}">stop</button>`
        : `<button class="primary2" data-start="${esc(m.id)}">start</button>`) : ''}
      <button class="ghost danger" data-del="${esc(m.id)}">delete</button>
    </div>
  </article>`;
}

function bindCardHandlers(card){
  const id = card.getAttribute('data-id');
  const getModel = () => (M && M.models || []).find(x => x.id === id);
  const busy = async (btn, fn) => {
    btn.disabled = true;
    mmsg(id + ': …');
    try {
      const d = await fn();
      if (d === false) { mmsg(''); return false; }
      await loadModels({clearCardId: id});
      return d;
    }
    catch(e){ mmsg(id + ': ' + (e.message||e), true); }
    finally { btn.disabled = false; }
  };
  const save = card.querySelector('[data-save]');
  if (save) save.onclick = () => busy(save, async () => {
    const m = getModel();
    await call('api/models/profile', {model: id, spec: collectCard(card, m)});
    mmsg(m && m.running ? (id + ': saved - restart to apply') : (id + ': saved'));
  });
  const start = card.querySelector('[data-start]');
  if (start) start.onclick = () => busy(start, async () => {
    const d = await call('api/models/launch', {model: id});
    mmsg(id + ': started on GPU ' + (d.gpus||[]).join(',') + ' · port ' + d.port);
  });
  const stop = card.querySelector('[data-stop]');
  if (stop) stop.onclick = () => busy(stop, async () => {
    await call('api/models/stop', {model: id});
    mmsg(id + ': stopped');
  });
  const restart = card.querySelector('[data-restart]');
  if (restart) restart.onclick = () => busy(restart, async () => {
    const d = await call('api/models/restart', {model: id});
    mmsg(id + ': restarted on GPU ' + (d.gpus||[]).join(',') + ' · port ' + d.port);
  });
  const del = card.querySelector('[data-del]');
  if (del) del.onclick = () => busy(del, async () => {
    if (!confirm('Remove profile ' + id + ' from the catalog?')) return false;
    await call('api/models/profile/' + encodeURIComponent(id), undefined, 'DELETE');
    mmsg(id + ': profile removed');
  });
}

function renderProfiles(preserveDirty){
  const root = $('models');
  const modelsList = M.models || [];
  const keepIds = new Set();
  if (preserveDirty) {
    dirtyModelIds.forEach(id => keepIds.add(id));
    const focused = activeCardId();
    if (focused) keepIds.add(focused);
  }
  if (!preserveDirty || keepIds.size === 0) {
    root.innerHTML = modelsList.map(renderProfileCardHtml).join('');
    root.querySelectorAll('.mcard').forEach(bindCardHandlers);
    return;
  }
  const existingById = new Map();
  root.querySelectorAll('.mcard[data-id]').forEach(el => {
    existingById.set(el.getAttribute('data-id'), el);
  });
  const validIds = new Set(modelsList.map(m => m.id));
  existingById.forEach((el, id) => {
    if (!validIds.has(id)) {
      el.remove();
      dirtyModelIds.delete(id);
      existingById.delete(id);
    }
  });
  const tmp = document.createElement('div');
  modelsList.forEach((m, idx) => {
    const existing = existingById.get(m.id);
    let node;
    if (existing && keepIds.has(m.id)) {
      node = existing;
    } else {
      tmp.innerHTML = renderProfileCardHtml(m);
      node = tmp.firstElementChild;
      bindCardHandlers(node);
      if (existing) {
        existing.replaceWith(node);
      } else {
        const refNode = root.children[idx] || null;
        root.insertBefore(node, refNode);
      }
      return;
    }
    const refNode = root.children[idx] || null;
    if (refNode !== node) {
      root.insertBefore(node, refNode);
    }
  });
}

function cards(){
  $('links').innerHTML = (S.links||[]).map(l => {
    const rawUrl = String(l.url||'').trim();
    const lowUrl = rawUrl.toLowerCase();
    const safeUrl = (lowUrl.startsWith('https://') || lowUrl.startsWith('http://') || rawUrl.startsWith('/')) ? rawUrl : '#';
    return `<a class="link" href="${esc(safeUrl)}" target="_blank" rel="noopener noreferrer"><b>${esc(l.title)}</b><span>${esc(l.note)}</span></a>`;
  }).join('');
  $('hist').innerHTML = Object.entries(S.hist||{}).map(([id, rows]) => {
    if(!rows.length) return '';
    const max = Math.max(...rows.map(r=>r.gen_tps||0), 1);
    return `<div class="hrow"><div class="hname">${esc(id)}</div><div class="bars">`+
      rows.slice().reverse().map(r=>`<i class="${r.ok?'':'bad'}" title="${new Date(r.ts*1000).toLocaleString()}"
        style="height:${Math.max(3, Math.round((r.gen_tps||0)/max*46))}px"></i>`).join('')+
      `</div><div class="hlen">${fmt(rows[0].gen_tps)} tok/s</div></div>`;
  }).join('') || '<div class="dim">no benchmarks yet</div>';
}

const fmt = (v, d=1) => (v===null||v===undefined) ? '—' : Number(v).toFixed(d);
cards();

let T = null, testBusy = false;
const TEST_DEFAULT = 'qwen4-35b-a3b';

function syncTestModels(){
  const el = $('testmodel'); if (!el || !M) return;
  const list = (M.models || []).filter(m => m.base);
  const cur = el.value;
  el.innerHTML = list.map(m =>
    `<option value="${esc(m.id)}">${esc(m.label)}${m.online ? ' ●' : ''}</option>`).join('');
  if (list.length && !list.some(m => m.id === cur)) {
    const pick = list.find(m => m.id === TEST_DEFAULT) || list[0];
    el.value = pick.id;
  }
}

async function loadTestState(){
  if (testBusy) return;
  const el = $('testmodel'); if (!el || !el.value) return;
  try {
    T = await call('api/tests?model=' + encodeURIComponent(el.value), undefined, 'GET');
    renderTests();
  } catch(e){
    $('tests').innerHTML = '<div class="dim">tests are not answering: ' + esc(e.message || e) + '</div>';
  }
}

function renderTests(){
  if (!T) return;
  const last = T.last || {};
  const rows = Object.entries(last);
  const passed = rows.filter(([, r]) => r.ok).length;
  $('tsum').innerHTML = T.online
    ? `<span class="chip ok">online</span> <b>${esc(T.model)}</b> · latest results: ${passed}/${rows.length || '—'}`
    : `<span class="chip off">not running</span> <b>${esc(T.model)}</b> · <span class="dim">miyori-model start ${esc(T.model)}</span>`;
  $('tests').innerHTML = (T.catalog || []).map(t => {
    const r = last[t.id];
    const mark = r ? (r.ok ? '<span class="chip ok">pass</span>' : '<span class="chip off">fail</span>')
                   : '<span class="chip">not run yet</span>';
    return `<div class="tcard ${r ? (r.ok ? 'ok' : 'bad') : ''}">
      <div class="trow"><b>${esc(t.title)}</b>${t.heavy ? '<span class="chip warn">heavy</span>' : ''}${mark}</div>
      <div class="tdesc">${esc(t.note)}</div>
      ${r ? `<div class="tmeta">${fmt(r.gen_tps)} tok/s · ${fmt(r.wall_s, 2)} s · ${fmt(r.ttft_ms, 0)} ms TTFT</div>` : ''}
      ${r && r.answer ? `<pre class="tans">${esc(r.answer)}</pre>` : ''}
      ${r && !r.ok && r.detail ? `<div class="tdetail">${esc(r.detail)}</div>` : ''}
      <button class="ghost" data-runone="${esc(t.id)}" ${T.online ? '' : 'disabled'}>run</button>
    </div>`;
  }).join('') || '<div class="dim">test catalog is empty</div>';
  document.querySelectorAll('[data-runone]').forEach(btn => {
    btn.onclick = () => runTests([btn.getAttribute('data-runone')]);
  });
}

async function runTests(ids){
  if (testBusy) return;
  const model = $('testmodel').value;
  if (!model) return;
  testBusy = true;
  $('runall').disabled = true;
  $('tmsg').textContent = ids.length ? 'running: ' + ids.join(', ') : 'running the light tests…';
  try {
    const d = await call('api/tests/run', {model, tests: ids});
    $('tmsg').textContent = 'done: ' + d.summary.passed + '/' + d.summary.total +
      ' in ' + fmt(d.summary.wall_s, 1) + ' s';
  } catch(e){
    $('tmsg').textContent = 'error: ' + (e.message || e);
  } finally {
    testBusy = false;
    $('runall').disabled = false;
    await loadTestState();
  }
}

$('runall').onclick = () => runTests([]);
$('testmodel').onchange = () => {
  T = null; $('tsum').innerHTML = ''; $('tests').innerHTML = ''; loadTestState();
};

$('refresh').onclick = () => loadModels({forceAll: true});
$('checkbtn').onclick = async (e) => {
  e.target.disabled = true;
  $('checkmsg').textContent = 'checking…';
  try {
    const d = await call('api/models/check', undefined, 'GET');
    $('checkmsg').textContent = d.ok ? 'catalog is consistent'
      : ('problems: ' + (d.problems||[]).join(' | ')) + ((d.notes||[]).length ? ' · notes: ' + d.notes.join(' | ') : '');
    $('checkmsg').classList.toggle('bad', !d.ok);
  } catch(err){ $('checkmsg').textContent = 'error: ' + (err.message||err); }
  e.target.disabled = false;
};
$('addmodel').onclick = async () => {
  const id = prompt('Model id:', 'new-model');
  if (!id) return;
  const ports = (M.models||[]).map(m => m.port || 0);
  const nextPort = Math.max(8090, ...ports) + 1;
  try {
    await call('api/models/profile', {model: id, spec: {label: id, backend: 'llamacpp',
      gpus: [], port: nextPort, n_ctx: 16384, vram_mib: 0, args: ['--jinja'], note: 'new profile'}});
    mmsg('profile ' + id + ' created - fill in the GPU, the file and the flags');
    loadModels();
  } catch(e){ mmsg('error: ' + (e.message||e), true); }
};

$('bench').onclick = async () => {
  const btn = $('bench');
  btn.disabled = true;
  $('benchmsg').textContent = 'benchmark running…';
  try {
    const r = await fetch('api/bench',{method:'POST', headers:{'X-Miyori-Request':'1'}});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    $('benchmsg').textContent = (d.runs||[]).map(x=>x.target+': '+(x.ok?fmt(x.gen_tps)+' tok/s':'error')).join(' · ');
    setTimeout(()=>location.reload(), 1200);
  } catch(err) {
    $('benchmsg').textContent = 'error: ' + (err && err.message ? err.message : err);
  } finally {
    btn.disabled = false;
  }
};

loadModels({forceAll: true});
setInterval(() => loadModels({fromTimer: true}), 30000);
</script></body></html>
"""
