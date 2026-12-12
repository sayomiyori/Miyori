"""Miyori hub: model board, live speed bench, service links.

Runs behind a LAN bind or a reverse proxy with HTTP Basic auth.
"""
from __future__ import annotations

import base64
import hmac
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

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
    from agent.security import check_csrf
except ImportError:  # running as a script from hub/, not as a module
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from agent.security import check_csrf  # type: ignore[no-redef]

ROOT = Path(os.environ.get("MIYORI_ROOT", Path.home() / "miyori"))
HUB = Path(os.environ.get("MIYORI_HUB_DIR", ROOT / "hub"))
WORKSPACE = Path(os.environ.get("MIYORI_WORKSPACE", ROOT / "workspace"))
DB = Path(os.environ.get("MIYORI_BENCH_DB", HUB / "bench.sqlite"))
USER = os.environ.get("MIYORI_USER", "miyori")
PASS = os.environ.get("MIYORI_PASS", "")

# Targets are declared, never discovered: a board that benchmarks whatever it
# finds will happily hammer a production model. The list comes from
# MIYORI_HUB_TARGETS (JSON file or inline JSON), with a two-model fallback.
DEFAULT_TARGETS = [
    {
        "id": "local",
        "title": "Local model",
        "kind": "llama.cpp",
        "base": "http://127.0.0.1:8081",
        "model": "local-model",
        "note": "primary chat model",
        "bench": True,
    },
    {
        "id": "ollama",
        "title": "ollama",
        "kind": "ollama",
        "base": "http://127.0.0.1:11434",
        "model": "qwen3:0.6b",
        "note": "small local models, embeddings",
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

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
security = HTTPBasic(auto_error=False)


def auth(request: Request, cred: HTTPBasicCredentials | None = Depends(security)) -> str:
    if not PASS:
        raise HTTPException(503, "hub password not configured")
    if cred is None:
        raise HTTPException(401, "auth required", headers={"WWW-Authenticate": "Basic"})
    ok_user = hmac.compare_digest(cred.username.encode(), USER.encode())
    ok_pass = hmac.compare_digest(cred.password.encode(), PASS.encode())
    if not (ok_user and ok_pass):
        raise HTTPException(401, "bad credentials", headers={"WWW-Authenticate": "Basic"})
    check_csrf(request)
    return cred.username


def db() -> sqlite3.Connection:
    HUB.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=10)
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
    con.commit()
    return con


def gpu() -> list[dict]:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) == 5:
            rows.append({"index": p[0], "name": p[1], "used": p[2], "total": p[3], "util": p[4]})
    return rows


def workspace_stats() -> dict:
    idx = WORKSPACE / "index.sqlite"
    if not idx.exists():
        return {}
    try:
        con = sqlite3.connect(f"file:{idx}?mode=ro", uri=True, timeout=5)
        out = {}
        for table in ("projects", "sessions", "skills", "mcp_servers"):
            try:
                out[table] = con.execute(f"select count(*) from {table}").fetchone()[0]
            except sqlite3.Error:
                out[table] = 0
        con.close()
        return out
    except sqlite3.Error:
        return {}


async def probe(target: dict) -> dict:
    info = {"id": target["id"], "title": target.get("title", target["id"]),
            "kind": target.get("kind", "custom"), "model": target.get("model", ""),
            "note": target.get("note", ""), "online": False, "models": [],
            "bench": bool(target.get("bench"))}
    # Per-target credential, never a hard-coded branch for one known target.
    token_env = target.get("api_key_env")
    token = os.environ.get(token_env, "") if token_env else ""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(timeout=6) as cli:
            r = await cli.get(f"{target['base']}/v1/models", headers=headers)
            if r.status_code == 200:
                info["online"] = True
                info["models"] = [m.get("id") or m.get("name") for m in r.json().get("data", [])]
            if target["kind"] == "llama.cpp":
                p = await cli.get(f"{target['base']}/props")
                if p.status_code == 200:
                    props = p.json()
                    gen = props.get("default_generation_settings", {})
                    info["ctx"] = gen.get("n_ctx")
                    info["model_path"] = props.get("model_path", "")
                    info["slots"] = props.get("total_slots")
    except (httpx.HTTPError, ValueError):
        pass
    con = db()
    row = con.execute(
        "select ts, prompt_tps, gen_tps, ttft_ms, gen_tokens, ok from runs "
        "where target=? and ok=1 order by ts desc limit 1", (target["id"],)
    ).fetchone()
    con.close()
    if row:
        info["last"] = {"ts": row[0], "prompt_tps": row[1], "gen_tps": row[2],
                        "ttft_ms": row[3], "gen_tokens": row[4]}
    return info


async def bench(target: dict) -> dict:
    payload = {
        "model": target["model"],
        "messages": [{"role": "user", "content": BENCH_PROMPT}],
        "max_tokens": 160,
        "temperature": 0.0,
        "stream": True,
    }
    started = time.perf_counter()
    ttft = None
    chunks = 0
    text = 0
    prompt_tps = None
    err = ""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, read=240)) as cli:
            async with cli.stream("POST", f"{target['base']}/v1/chat/completions",
                                  json=payload) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread())[:200].decode("utf-8", "replace")
                    raise RuntimeError(f"HTTP {resp.status_code}: {body}")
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
                    tim = obj.get("timings") or {}
                    if tim.get("prompt_per_second"):
                        prompt_tps = round(float(tim["prompt_per_second"]), 2)
                    for ch in obj.get("choices", []):
                        d = ch.get("delta") or {}
                        piece = (d.get("content") or "") + (d.get("reasoning_content") or "")
                        if piece:
                            if ttft is None:
                                ttft = (time.perf_counter() - started) * 1000
                            text += len(piece)
                            chunks += 1
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        err = f"{type(exc).__name__}: {exc}"[:300]
    elapsed = time.perf_counter() - started
    gen_tps = round(chunks / elapsed, 2) if chunks and elapsed > 0 else None
    if ttft and elapsed > (ttft / 1000):
        gen_tps = round(chunks / (elapsed - ttft / 1000), 2)
    con = db()
    con.execute(
        "insert into runs values(?,?,?,?,?,?,?,?,?)",
        (time.time(), target["id"], target["model"], prompt_tps, gen_tps,
         ttft, chunks, 0 if err else 1, err or None),
    )
    con.commit()
    con.close()
    return {"target": target["id"], "ok": not err, "error": err, "prompt_tps": prompt_tps,
            "gen_tps": gen_tps, "ttft_ms": round(ttft, 1) if ttft else None,
            "gen_tokens": chunks, "chars": text, "wall_s": round(elapsed, 2)}


def history(target_id: str, limit: int = 12) -> list[dict]:
    con = db()
    rows = con.execute(
        "select ts, prompt_tps, gen_tps, ttft_ms, gen_tokens, ok from runs "
        "where target=? order by ts desc limit ?", (target_id, limit)
    ).fetchall()
    con.close()
    return [{"ts": r[0], "prompt_tps": r[1], "gen_tps": r[2],
             "ttft_ms": r[3], "gen_tokens": r[4], "ok": bool(r[5])} for r in rows]


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "ts": time.time()}


@app.get("/api/state")
async def api_state(_: str = Depends(auth)) -> JSONResponse:
    cards = [await probe(t) for t in TARGETS]
    return JSONResponse({"cards": cards, "gpu": gpu(), "links": LINKS,
                         "workspace": workspace_stats(), "ts": time.time()})


@app.post("/api/bench/{target_id}")
async def api_bench(target_id: str, _: str = Depends(auth)) -> JSONResponse:
    target = next((t for t in TARGETS if t["id"] == target_id), None)
    if target is None or not target["bench"]:
        raise HTTPException(404, "unknown target")
    return JSONResponse(await bench(target))


@app.post("/api/bench")
async def api_bench_all(_: str = Depends(auth)) -> JSONResponse:
    out = []
    for t in TARGETS:
        if t["bench"]:
            out.append(await bench(t))
    return JSONResponse({"runs": out})


def test_runs(model: str) -> dict:
    """Last result per test, so the panel survives a reload."""
    con = db()
    rows = con.execute(
        "select ts, test, ok, wall_s, ttft_ms, gen_tps, detail, answer from tests "
        "where model=? order by ts desc", (model,)
    ).fetchall()
    con.close()
    last: dict[str, dict] = {}
    for ts, name, ok, wall, ttft, gts, detail, answer in rows:
        last.setdefault(name, {"ts": ts, "ok": bool(ok), "wall_s": wall,
                               "ttft_ms": ttft, "gen_tps": gts,
                               "detail": detail, "answer": answer})
    return last


def store_tests(model: str, results: list[dict]) -> None:
    con = db()
    con.executemany(
        "insert into tests values(?,?,?,?,?,?,?,?,?)",
        [(time.time(), model, r.get("id"), 1 if r.get("ok") else 0,
          r.get("wall_s"), r.get("ttft_ms"), r.get("gen_tps"),
          (r.get("detail") or "")[:500], (r.get("answer") or "")[:1200])
         for r in results],
    )
    con.commit()
    con.close()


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
    profs = registry.profiles()
    name = model or next(iter(profs), "")
    if name not in profs:
        raise HTTPException(404, f"no such profile: {name}")
    return JSONResponse({"model": name, "base": registry.base_for(name),
                         "online": registry.online(name),
                         "catalog": model_tests.catalog(), "last": test_runs(name)})


@app.post("/api/tests/run")
async def api_tests_run(body: TestsIn, _: str = Depends(auth)) -> JSONResponse:
    api_model, base, online, token = _test_target(body.model)
    known = {t["id"] for t in model_tests.catalog()}
    bad = [t for t in body.tests if t not in known]
    if bad:
        raise HTTPException(400, f"unknown tests: {', '.join(bad)}")
    if not online:
        raise HTTPException(409, f"{body.model} is not running - miyori-model start {body.model}")
    out = await model_tests.run(base, api_model, body.tests or None, token=token)
    out["model"] = body.model
    store_tests(body.model, out["results"])
    return JSONResponse(out)


if models_api is not None:
    app.include_router(models_api.router, dependencies=[Depends(auth)])


def embed_state(payload: str) -> str:
    """Escape a JSON payload for a <script> block without changing its meaning."""
    return payload.replace("</", "<\\/")


@app.get("/")
async def index(_: str = Depends(auth)) -> HTMLResponse:
    cards = [await probe(t) for t in TARGETS]
    hist = {t["id"]: history(t["id"]) for t in TARGETS}
    stats = workspace_stats()
    payload = json.dumps({"cards": cards, "gpu": gpu(), "links": LINKS,
                          "workspace": stats, "hist": hist}, ensure_ascii=False)
    return HTMLResponse(PAGE.replace("__STATE__", embed_state(payload)))


@app.get("/app.css")
async def css() -> HTMLResponse:
    path = Path(__file__).with_name("style.css")
    try:
        body = path.read_text(encoding="utf-8")
    except OSError:
        body = STYLE
    return HTMLResponse(body, media_type="text/css")


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<base href="/hub/">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Miyori - models</title><link rel="stylesheet" href="app.css"></head>
<body>
<header>
  <div class="brand"><span class="logo">MI</span> Miyori <b>hub</b></div>
  <div class="sub">models, GPUs, benchmarks - self-hosted</div>
  <nav><a href="/hub/">board</a><a href="/agent/">agent</a><a href="/">chat</a></nav>
</header>
<main>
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
      <select id="testmodel"></select>
      <button id="runall" class="primary">run all</button>
      <span id="tmsg" class="dim"></span>
    </div></div>
  <div id="tsum" class="tsum"></div>
  <div id="tests" class="tgrid"></div>
</section>
<section class="panel"><h2>Hardware</h2><div id="gpu" class="gpu"></div>
<div id="ws" class="ws"></div></section>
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

async function loadModels(){
  try { M = await call('api/models', undefined, 'GET'); renderSwitch();
    syncTestModels(); loadTestState(); mmsg(''); }
  catch(e){ $('models').innerHTML = '<div class="dim">catalog is not answering: '+esc(e.message||e)+'</div>'; }
}

function gpuName(i){
  const g = (M.gpu||[]).find(x => x.index === i);
  return g ? g.name.replace('NVIDIA ','') : 'GPU ' + i;
}

function renderSwitch(){
  if (!M) return;
  renderGpus();
  renderRoles();
  renderProfiles();
}

function renderGpus(){
  $('gpus').innerHTML = (M.gpu||[]).map(g => {
    const pinned = (M.models||[]).filter(m => (m.gpus||[]).includes(g.index));
    const pct = Math.max(0, Math.min(100, Math.round(g.used_mib / g.total_mib * 100)));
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
    `<option value="${esc(m.id)}"${m.id===current?' selected':''}>${esc(m.label)}${(m.gpus||[]).length?' · GPU '+m.gpus.join(','):''}${m.online?' ●':''}</option>`).join('');
}

function renderRoles(){
  const rows = Object.entries(M.roles||{}).map(([role, model]) =>
    `<div class="rrow"><b>${esc(role)}</b>
      <select data-role="${esc(role)}">${modelOptions(model)}</select>
      <button class="primary" data-goswitch="${esc(role)}">switch</button></div>`).join('') || '';
  $('roles').innerHTML = rows + `
    <div class="rrow"><b>＋</b>
      <input id="newrole" placeholder="role name">
      <select id="newrolemodel">${modelOptions('')}</select>
      <button class="ghost" id="addrole">add</button></div>`;

  document.querySelectorAll('button[data-goswitch]').forEach(btn => {
    btn.onclick = async () => {
      const role = btn.getAttribute('data-goswitch');
      const model = document.querySelector(`select[data-role="${role}"]`).value;
      btn.disabled = true;
      mmsg(role + ': starting ' + model + '…');
      try {
        const d = await call('api/models/switch', {role, model, start: true});
        mmsg(role + ' -> ' + model + ' · GPU ' + (d.gpus||[]).join(',') + ' · port ' + d.port +
          (d.evicted && d.evicted.length ? ' · evicted: ' + d.evicted.join(', ') : ''));
      } catch(e){ mmsg('error: ' + (e.message||e), true); }
      btn.disabled = false;
      loadModels();
    };
  });
  $('addrole').onclick = async () => {
    const role = $('newrole').value.trim(), model = $('newrolemodel').value;
    if (!role) return mmsg('role name is empty', true);
    try { await call('api/models/role', {role, model}); mmsg('role ' + role + ' -> ' + model); }
    catch(e){ return mmsg('error: ' + (e.message||e), true); }
    loadModels();
  };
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
    const pathEl = card.querySelector('.f-path');
    if (pathEl && pathEl.value.trim()) spec.model_path = pathEl.value.trim();
    const cwdEl = card.querySelector('.f-cwd');
    if (cwdEl && cwdEl.value.trim()) spec.cwd = cwdEl.value.trim();
    const mm = card.querySelector('.f-mmproj');
    if (mm) spec.mmproj = mm.value.trim();
    spec.gpus = [...card.querySelectorAll('input[data-gpu]:checked')].map(x => parseInt(x.dataset.gpu, 10));
    spec.args = card.querySelector('.f-args').value.trim().split(/\\s+/).filter(Boolean);
    if (m.subcmd) spec.subcmd = m.subcmd;
  } else {
    spec.base = card.querySelector('.f-base').value.trim();
    spec.token_env = card.querySelector('.f-token').value.trim();
    spec.gpus = m.gpus || [];
    spec.vram_mib = m.vram_mib || 0;
  }
  return spec;
}

function renderProfiles(){
  $('models').innerHTML = (M.models||[]).map(m => {
    const status = m.online ? '<span class="chip ok">online</span>'
      : (m.running ? '<span class="chip warn">alive</span>' : '<span class="chip off">stopped</span>');
    const rolesChips = (m.roles||[]).map(r => `<span class="pin on">${esc(r)}</span>`).join('')
      || '<span class="dim">no role bound</span>';
    const gpuBoxes = (M.gpu||[]).map(g =>
      `<label class="gbox"><input type="checkbox" data-gpu="${g.index}" ${(m.gpus||[]).includes(g.index)?'checked':''}> GPU ${g.index}</label>`).join('')
      || '<span class="dim">no GPUs declared</span>';
    const isExternal = m.backend === 'external';
    const isLlama = m.backend === 'llamacpp';
    const isSeppia = m.backend === 'seppia';
    const existsWarn = (isLlama || m.backend === 'vllm') && m.model_exists === false ? '<span class="bad">model file missing</span>' : '';
    return `<article class="mcard ${m.online?'on':(m.running?'load':'off')}" data-id="${esc(m.id)}">
      <div class="mttl"><div class="mtop"><input class="f-label" value="${esc(m.label)}">${status}</div>
        <div class="mid">${esc(m.id)} · ${esc(m.backend)} ${existsWarn}</div></div>
      ${!isExternal ? `
        <div class="frow"><span class="flab">GPUs</span>${gpuBoxes}</div>
        <div class="fgrid">
          <label>port<input class="f-port" type="number" value="${m.port||''}"></label>
          <label>context<input class="f-ctx" type="number" value="${m.n_ctx||''}" placeholder="0 - from the model"></label>
          ${isLlama ? `<label>GPU layers<input class="f-ngl" value="${m.n_gpu_layers==null?'':m.n_gpu_layers}" placeholder="empty = auto (--fit)"></label>` : ''}
          <label>VRAM, MiB<input class="f-vram" type="number" value="${m.vram_mib||0}"></label>
        </div>
        ${isLlama ? `
        <div class="fgrid">
          <label>tensor-split<input class="f-tsplit" value="${esc(m.tensor_split||'')}" placeholder="e.g. 3,1 - card shares"></label>
          <label class="chkbox"><input type="checkbox" class="f-kvoff" ${m.kv_offload!==false?'checked':''}> KV cache in VRAM</label>
        </div>
        <div class="hint">context: 16-32k fits one card · 100k+ needs both cards (leave GPU layers empty for --fit) or uncheck "KV cache in VRAM" to keep the cache in RAM · after editing: save then restart</div>` : ''}
        ${isSeppia ? `<label class="wide">weights dir (cwd)<input class="f-cwd" value="${esc(m.cwd||'')}" spellcheck="false"></label>` : ''}
        <label class="wide">model file${isSeppia ? ' (optional)' : ''}<input class="f-path" value="${esc(m.model_path||'')}" spellcheck="false"></label>
        ${(isLlama || isSeppia) ? `<label class="wide">mmproj<input class="f-mmproj" value="${esc(m.mmproj||'')}" spellcheck="false"></label>` : ''}
        <div class="frow"><span class="flab">flags</span><textarea class="f-args" rows="2" spellcheck="false">${esc((m.args||[]).join(' '))}</textarea></div>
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
        ${!isExternal ? (m.running
          ? `<button class="ghost" data-restart="${esc(m.id)}">restart</button>
             <button class="ghost" data-stop="${esc(m.id)}">stop</button>`
          : `<button class="primary2" data-start="${esc(m.id)}">start</button>`) : ''}
        <button class="ghost danger" data-del="${esc(m.id)}">delete</button>
      </div>
    </article>`;
  }).join('');

  document.querySelectorAll('.mcard').forEach(card => {
    const id = card.getAttribute('data-id');
    const m = (M.models||[]).find(x => x.id === id);
    const busy = async (btn, fn) => {
      btn.disabled = true;
      mmsg(id + ': …');
      try { const d = await fn(); mmsg(id + ': ok'); loadModels(); return d; }
      catch(e){ mmsg(id + ': ' + (e.message||e), true); }
      finally { btn.disabled = false; }
    };
    const save = card.querySelector('[data-save]');
    if (save) save.onclick = () => busy(save, async () => {
      await call('api/models/profile', {model: id, spec: collectCard(card, m)});
      if (m.running) mmsg(id + ': saved - restart to apply');
    });
    const start = card.querySelector('[data-start]');
    if (start) start.onclick = () => busy(start, async () => {
      const d = await call('api/models/launch', {model: id});
      mmsg(id + ': started on GPU ' + (d.gpus||[]).join(',') + ' · port ' + d.port);
    });
    const stop = card.querySelector('[data-stop]');
    if (stop) stop.onclick = () => busy(stop, async () => {
      const d = await call('api/models/stop', {model: id});
      mmsg(id + ': stopped');
    });
    const restart = card.querySelector('[data-restart]');
    if (restart) restart.onclick = () => busy(restart, async () => {
      const d = await call('api/models/restart', {model: id});
      mmsg(id + ': restarted on GPU ' + (d.gpus||[]).join(',') + ' · port ' + d.port);
    });
    const del = card.querySelector('[data-del]');
    if (del) del.onclick = () => busy(del, async () => {
      if (!confirm('Remove profile ' + id + ' from the catalog?')) return;
      await call('api/models/profile/' + encodeURIComponent(id), undefined, 'DELETE');
      mmsg(id + ': profile removed');
    });
  });
}

function cards(){
  $('cards') && ($('cards').innerHTML = (S.cards||[]).map(c => `
    <article class="card ${c.online?'on':'off'}">
      <div class="ttl"><i class="dot"></i>${esc(c.title)}</div>
      <div class="kind">${esc(c.kind)}${c.ctx? ' · ctx '+c.ctx : ''}</div>
      <div class="model">${esc(c.model)}</div>
      <div class="note">${esc(c.note||'')}</div>
      <div class="metrics">
        <div><b>${c.last?fmt(c.last.gen_tps):'—'}</b><span>tok/s</span></div>
        <div><b>${c.last?fmt(c.last.ttft_ms,0):'—'}</b><span>ttft, ms</span></div>
        <div><b>${c.last?fmt(c.last.prompt_tps):'—'}</b><span>prompt t/s</span></div>
      </div>
      ${c.online && c.bench ? `<a class="go" href="api/bench/${c.id}" onclick="return false">bench</a>`:''}
    </article>`).join(''));
  document.querySelectorAll('.go').forEach(el => {
    el.onclick = async () => {
      const id = el.getAttribute('href').split('/').pop();
      el.textContent='…';
      const r = await fetch('api/bench/'+id,{method:'POST', headers:{'X-Miyori-Request':'1'}});
      const d = await r.json();
      el.textContent = d.ok ? fmt(d.gen_tps)+' tok/s' : 'error';
      setTimeout(()=>location.reload(), 800);
    };
  });
  $('gpu').innerHTML = (S.gpu||[]).map(g =>
    `<div class="gpucard"><b>GPU ${g.index}</b> ${esc(g.name)}<div class="bar"><i style="width:${Math.round(g.used/g.total*100)}%"></i></div>
     <span>${g.used}/${g.total} MiB · ${g.util}%</span></div>`).join('');
  $('ws').innerHTML = S.workspace && Object.keys(S.workspace).length
    ? Object.entries(S.workspace).map(([k,v])=>`<span class="chip">${esc(k)}: <b>${v}</b></span>`).join('')
    : '<span class="chip dim">workspace is empty</span>';
  $('links').innerHTML = (S.links||[]).map(l =>
    `<a class="link" href="${l.url}" target="_blank"><b>${esc(l.title)}</b><span>${esc(l.note)}</span></a>`).join('');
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
const TEST_DEFAULT = 'qwen4-35b';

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

$('refresh').onclick = () => loadModels();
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

$('bench').onclick = async (e) => {
  e.target.disabled = true;
  $('benchmsg').textContent = 'benchmark running…';
  const r = await fetch('api/bench',{method:'POST', headers:{'X-Miyori-Request':'1'}}); const d = await r.json();
  $('benchmsg').textContent = (d.runs||[]).map(x=>x.target+': '+(x.ok?fmt(x.gen_tps)+' tok/s':'error')).join(' · ');
  setTimeout(()=>location.reload(), 1200);
};

loadModels();
setInterval(loadModels, 30000);
</script></body></html>
"""

STYLE = """
:root{
  --bg:#f6f4f2;--pnl:#ffffff;--pnl2:#faf8f7;--line:#e7e0dc;--line2:#d9cfc9;
  --tx:#191b20;--dm:#6f7480;--ac:#d0342c;--ac2:#a3211b;--ok:#177245;
  --warn:#b7791f;--no:#c0392b;--mono:ui-monospace,"JetBrains Mono",Consolas,monospace;
}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--tx);
  font:15px/1.55 -apple-system,"Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased}
header{position:sticky;top:0;z-index:5;padding:14px 28px;border-bottom:1px solid var(--line);
  background:#fff;display:flex;flex-wrap:wrap;gap:14px;align-items:baseline}
.brand{font-size:19px;font-weight:700;display:flex;align-items:center;gap:10px}
.logo{background:var(--ac);color:#fff;border-radius:8px;padding:2px 9px;font-size:14px;letter-spacing:1px}
.brand b{color:var(--ac)}
.sub{color:var(--dm);font-size:12.5px}
nav{margin-left:auto;display:flex;gap:6px}
nav a{color:var(--dm);text-decoration:none;font-size:13px;padding:5px 12px;border-radius:8px;border:1px solid var(--line)}
nav a:hover{color:var(--ac);border-color:var(--ac)}
main{padding:18px 36px 48px}
.panel{background:var(--pnl);border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin-bottom:16px;
  box-shadow:0 1px 2px rgba(20,20,20,.04)}
.panel h2{font-size:11.5px;text-transform:uppercase;letter-spacing:1.1px;color:var(--dm);margin:0;font-weight:700}
.phead{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-bottom:14px}
.phead .tools{margin-left:auto;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.row{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
button{background:#fff;color:var(--tx);border:1px solid var(--line2);padding:8px 15px;border-radius:9px;
  cursor:pointer;font-size:13px;transition:border-color .15s,background .15s,color .15s}
button:hover{border-color:var(--ac);color:var(--ac)}
button:disabled{opacity:.5;cursor:default}
button.primary{background:var(--ac);border-color:var(--ac);color:#fff}
button.primary:hover{background:var(--ac2);color:#fff}
button.primary2{background:#fff;border-color:var(--ac);color:var(--ac)}
button.primary2:hover{background:#fdf0ef}
button.danger:hover{background:#fdf0ef;color:var(--no);border-color:var(--no)}
.chip{font-size:11.5px;border:1px solid var(--line2);border-radius:20px;padding:2px 10px;
  color:var(--dm);font-family:var(--mono)}
.chip.ok{color:var(--ok);border-color:#bfe0cf;background:#f2faf6}
.chip.warn{color:var(--warn);border-color:#ead9b9;background:#fdf8ee}
.chip.off{color:var(--no);border-color:#eec8c4;background:#fdf1f0}
.chip.dim{opacity:.7}
.pin{font-size:11.5px;border:1px solid var(--line2);border-radius:20px;padding:2px 10px;color:var(--dm)}
.pin.on{color:var(--ac);border-color:#eec8c4;background:#fdf1f0}
.dim{color:var(--dm);font-size:12.5px}
.bad{color:var(--no);font-weight:600}
#mmsg,#checkmsg{font-size:12.5px}
#mmsg.bad,#checkmsg.bad{color:var(--no)}
.gpus{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px;margin-bottom:16px}
.gpucard{background:var(--pnl2);border:1px solid var(--line);border-radius:12px;padding:12px 14px;font-size:12.5px}
.gttl{display:flex;gap:8px;align-items:center;margin-bottom:7px}
.gttl b{font-size:13px}
.bar{height:6px;background:#efe9e6;border-radius:4px;margin:6px 0;overflow:hidden}
.bar i{display:block;height:100%;background:linear-gradient(90deg,var(--ac),var(--ac2))}
.ginfo{color:var(--dm);font-family:var(--mono);font-size:11.5px}
.gpins{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.roles{display:flex;flex-direction:column;gap:8px;margin-bottom:18px;padding:12px;
  background:var(--pnl2);border:1px solid var(--line);border-radius:12px}
.rrow{display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:12.5px}
.rrow b{color:var(--ac);font-family:var(--mono);min-width:86px}
.rrow select{background:#fff;color:var(--tx);border:1px solid var(--line2);border-radius:8px;
  padding:6px 10px;font-size:12.5px;flex:1;min-width:220px;max-width:560px}
.rrow input{background:#fff;border:1px solid var(--line2);border-radius:8px;padding:6px 10px;font-size:12.5px}
.mgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:14px}
.mcard{position:relative;background:var(--pnl2);border:1px solid var(--line);border-radius:14px;
  padding:14px 16px;display:flex;flex-direction:column;gap:9px;overflow:hidden}
.mcard::before{content:"";position:absolute;inset:0 auto 0 0;width:3px;background:var(--line2)}
.mcard.on::before{background:var(--ok)}
.mcard.load::before{background:var(--warn)}
.mcard.off::before{background:var(--no)}
.mtop{display:flex;gap:10px;align-items:center;justify-content:space-between}
.mttl .mid{font-family:var(--mono);font-size:11.5px;color:var(--dm);margin-top:3px;word-break:break-all}
input,textarea,select{font-family:inherit;color:var(--tx);background:#fff;border:1px solid var(--line2);
  border-radius:8px;padding:6px 10px;font-size:13px}
input:focus,textarea:focus,select:focus{outline:none;border-color:var(--ac);box-shadow:0 0 0 3px rgba(208,52,44,.09)}
.f-label{font-weight:650;font-size:14.5px;flex:1;min-width:0}
.frow{display:flex;gap:8px;align-items:flex-start;flex-wrap:wrap}
.flab{font-size:11.5px;color:var(--dm);text-transform:uppercase;letter-spacing:.6px;padding-top:8px;min-width:52px}
.fgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px}
.fgrid label,.wide{display:flex;flex-direction:column;gap:4px;font-size:11.5px;color:var(--dm)}
.wide input,.wide textarea{width:100%}
.chkbox{display:flex;gap:8px;align-items:center;font-size:12.5px;color:var(--tx);padding-top:4px}
.chkbox input{accent-color:var(--ac)}
.hint{font-size:11.5px;color:var(--dm);line-height:1.45}
.gbox{display:inline-flex;gap:6px;align-items:center;font-size:12.5px;color:var(--tx);
  border:1px solid var(--line2);border-radius:8px;padding:5px 10px;cursor:pointer}
.gbox input{accent-color:var(--ac);margin:0}
.chk{display:flex;gap:8px;align-items:center;font-size:12.5px;color:var(--tx)}
.chk input{accent-color:var(--ac)}
.mroles{display:flex;gap:6px;flex-wrap:wrap}
.mbtns{display:flex;gap:8px;flex-wrap:wrap;margin-top:2px}
.addrow{display:flex;gap:12px;align-items:center;margin-top:14px;flex-wrap:wrap}
.card{position:relative;background:var(--pnl);border:1px solid var(--line);border-radius:14px;
  padding:15px 16px 14px;display:flex;flex-direction:column;gap:4px;overflow:hidden}
.card::before{content:"";position:absolute;inset:0 auto 0 0;width:3px;background:var(--no)}
.card.on{border-color:#d9e8e0}
.card.on::before{background:var(--ok)}
.card.off{opacity:.7}
.card:hover{border-color:var(--line2)}
.ttl{font-weight:650;font-size:15.5px;display:flex;align-items:center;gap:8px}
.dot{width:7px;height:7px;border-radius:50%;background:var(--no);flex:none}
.card.on .dot{background:var(--ok);box-shadow:0 0 0 3px rgba(23,114,69,.12)}
.kind{font-size:11.5px;color:var(--dm);text-transform:uppercase;letter-spacing:.6px}
.model{font-family:var(--mono);font-size:12.5px;color:#5d4a48;word-break:break-all}
.note{font-size:12.5px;color:var(--dm);min-height:19px}
.metrics{display:flex;gap:14px;margin-top:8px;font-family:var(--mono)}
.metrics div{display:flex;flex-direction:column;gap:1px}
.metrics b{font-size:15px;font-weight:600}
.metrics span{font-size:10.5px;color:var(--dm);text-transform:uppercase;letter-spacing:.5px}
.go{align-self:flex-start;margin-top:10px;font-size:12px;color:var(--ac);border:1px solid var(--line2);
  padding:4px 12px;border-radius:8px;cursor:pointer;text-decoration:none;user-select:none}
.go:hover{border-color:var(--ac);background:#fdf0ef}
#benchmsg{font-size:13px;color:var(--dm)}
.hist{display:flex;flex-direction:column;gap:9px;margin-top:16px}
.hrow{display:grid;grid-template-columns:110px 1fr 96px;gap:12px;align-items:end;font-size:12px}
.hname{color:var(--dm);font-family:var(--mono);padding-bottom:3px}
.hlen{text-align:right;font-family:var(--mono)}
.bars{display:flex;gap:4px;align-items:flex-end;height:50px}
.bars i{display:block;width:12px;border-radius:3px 3px 0 0;background:linear-gradient(180deg,var(--ac),var(--ac2));opacity:.85}
.bars i.bad{background:linear-gradient(180deg,var(--no),#7a2b22)}
.gpu{display:flex;gap:14px;flex-wrap:wrap}
.gpu .gpucard{min-width:240px;flex:1}
.ws{margin-top:14px;display:flex;gap:8px;flex-wrap:wrap}
.links{display:flex;gap:12px;flex-wrap:wrap}
.link{display:flex;flex-direction:column;gap:3px;background:var(--pnl2);border:1px solid var(--line);
  border-radius:11px;padding:11px 15px;text-decoration:none;color:var(--tx);min-width:210px;flex:1;
  transition:border-color .15s,transform .15s}
.link:hover{border-color:var(--ac);transform:translateY(-1px)}
.link b{font-size:13.5px}
.link span{font-size:12px;color:var(--dm)}
.tsum{margin:0 0 12px;display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:13px}
.tgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px}
.tcard{position:relative;background:var(--pnl2);border:1px solid var(--line);border-radius:12px;
  padding:12px 14px;display:flex;flex-direction:column;gap:7px;overflow:hidden}
.tcard::before{content:"";position:absolute;inset:0 auto 0 0;width:3px;background:var(--line2)}
.tcard.ok::before{background:var(--ok)}
.tcard.bad::before{background:var(--no)}
.trow{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.trow b{font-size:13.5px}
.tdesc{font-size:12px;color:var(--dm);line-height:1.4}
.tmeta{font-family:var(--mono);font-size:11.5px;color:var(--dm)}
.tans{margin:0;background:#fff;border:1px solid var(--line);border-radius:8px;padding:8px 10px;
  font:11.5px/1.45 var(--mono);color:var(--tx);max-height:120px;overflow:auto;
  white-space:pre-wrap;word-break:break-word}
.tdetail{font-size:12px;color:var(--no)}
.tcard button{align-self:flex-start}
footer{padding:4px 28px 30px;color:#9aa0a8;font-size:11.5px;font-family:var(--mono);letter-spacing:.3px}
@media (max-width:720px){
  main,header{padding-left:14px;padding-right:14px}
  .mgrid{grid-template-columns:1fr}
  .hrow{grid-template-columns:78px 1fr 72px}
}
"""
