"""Stage 5 Roadmap v3 tests: registry HTTP hardening, Hub bench/UI, GPU workers, traceproxy."""
from __future__ import annotations

import asyncio
import base64
from http.server import ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import types
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from hub import app as hub_app
from hub import model_tests
from models import api as models_api
from models import registry
from traceproxy import aggregator, trace_proxy

ROOT = Path(__file__).resolve().parents[1]


def _load_script(rel_path: str, name: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_registry_http_hardening_args_paths_ssrf_and_token_env(monkeypatch, tmp_path):
    cat = tmp_path / "profiles.json"
    cat.write_text(
        json.dumps(
            {
                "policy": {"excluded_gpus": [1]},
                "defaults": {},
                "roles": {},
                "profiles": {
                    "cmd-svc": {
                        "backend": "command",
                        "bin": "/usr/bin/env",
                        "args": ["python3", "serve.py"],
                        "port": 8099,
                        "gpus": [0],
                    },
                    "llama-a": {
                        "backend": "llamacpp",
                        "model_path": "/srv/models/a.gguf",
                        "port": 8095,
                        "gpus": [0],
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat)
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")

    # Command profile args/model_path/cwd/backend/subcmd are locked over HTTP
    with pytest.raises(registry.RegistryError, match="command backend"):
        registry.upsert_profile("cmd-svc", {"args": ["bash", "-c", "id"]}, from_http=True)
    with pytest.raises(registry.RegistryError, match="command backend"):
        registry.upsert_profile("cmd-svc", {"model_path": "/tmp/x"}, from_http=True)
    with pytest.raises(registry.RegistryError, match="command backend"):
        registry.upsert_profile("cmd-svc", {"cwd": "/tmp"}, from_http=True)
    with pytest.raises(registry.RegistryError, match="command backend"):
        registry.upsert_profile("cmd-svc", {"backend": "llamacpp"}, from_http=True)
    with pytest.raises(registry.RegistryError, match="subcmd cannot be modified"):
        registry.upsert_profile("llama-a", {"subcmd": "/tmp/pwn.py"}, from_http=True)

    # Inherited defaults.backend == "command" also blocked on new HTTP profile
    cat_cmd_def = tmp_path / "profiles_cmd_def.json"
    cat_cmd_def.write_text(
        json.dumps({"policy": {"excluded_gpus": [1]}, "defaults": {"backend": "command"}, "roles": {}, "profiles": {}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_cmd_def)
    with pytest.raises(registry.RegistryError, match="command backend"):
        registry.upsert_profile("sneaky", {"port": 8098}, from_http=True)
    monkeypatch.setattr(registry, "CATALOG", cat)

    # Dangerous flags in args blocked over HTTP (underscore/case normalization, vLLM plugins, llama-server, -p)
    for bad_args in (
        ["--host", "0.0.0.0"],
        ["--host=0.0.0.0"],
        ["-H", "0.0.0.0"],
        ["-H0.0.0.0"],
        ["--port", "9999"],
        ["-p", "9999"],
        ["-p9999"],
        ["--trust-remote-code"],
        ["--trust_remote_code"],
        ["--TRUST_REMOTE_CODE"],
        ["--api-key=secret"],
        ["--api_key=secret"],
        ["--api-key-file=/etc/passwd"],
        ["--ssl-keyfile", "/etc/key"],
        ["--ssl_keyfile=/etc/key"],
        ["--ssl-key-file=/etc/key"],
        ["--ssl-certfile=/etc/cert"],
        ["--ssl-cert-file=/etc/cert"],
        ["--tool-parser-plugin", "/tmp/evil.py"],
        ["--reasoning_parser_plugin=/tmp/evil.py"],
        ["--middleware", "evil.mod"],
        ["--logits-processors", "evil.lp"],
        ["--config", "/tmp/c.yaml"],
        ["--config-file=/tmp/c.yaml"],
        ["--path", "/etc"],
        ["--log-file=/tmp/pwn.log"],
    ):
        with pytest.raises(registry.RegistryError, match="forbidden over HTTP"):
            registry.upsert_profile("llama-a", {"args": bad_args}, from_http=True)

    # Legitimate flags allowed
    updated = registry.upsert_profile("llama-a", {"args": ["--jinja", "--flash-attn"]}, from_http=True)
    assert updated["args"] == ["--jinja", "--flash-attn"]

    # Path traversal rejected over HTTP (including drafter_path and chat_template)
    for pfield in ("model_path", "cwd", "mmproj", "drafter_path", "chat_template"):
        with pytest.raises(registry.RegistryError, match="parent directory traversal"):
            registry.upsert_profile("llama-a", {pfield: "/srv/models/../../etc/passwd"}, from_http=True)

    # SSRF / metadata / non-canonical IPv4 blocked for external base
    for bad_base in (
        "http://169.254.169.254/latest",
        "http://0.0.0.0:8000",
        "http://[::]:8000",
        "http://2852039166/",
        "http://0x7f000001/",
        "http://[64:ff9b::169.254.169.254]/",
        "http://metadata.goog/",
    ):
        with pytest.raises(registry.RegistryError, match="blocked"):
            registry.upsert_profile("ext-new", {"backend": "external", "base": bad_base}, from_http=True)

    # Binding non-empty token_env over HTTP is blocked (prevents 2-step exfiltration)
    registry.upsert_profile("ext-two-step", {"backend": "external", "base": "https://api.example.com"}, from_http=True)
    with pytest.raises(registry.RegistryError, match="token_env cannot be bound over HTTP"):
        registry.upsert_profile("ext-two-step", {"token_env": "MIYORI_MODEL_TOKEN_TEST"}, from_http=True)

    # Scheme/port origin change on an existing profile with token_env is blocked
    registry.upsert_profile(
        "ext-disk",
        {"backend": "external", "base": "https://api.example.com", "token_env": "MIYORI_MODEL_TOKEN_DISK"},
        from_http=False,
    )
    with pytest.raises(registry.RegistryError, match="clear token_env"):
        registry.upsert_profile("ext-disk", {"base": "http://api.example.com"}, from_http=True)
    with pytest.raises(registry.RegistryError, match="clear token_env"):
        registry.upsert_profile("ext-disk", {"base": "https://api.example.com:8443"}, from_http=True)
    # Clearing token_env over HTTP is allowed
    cleared = registry.upsert_profile("ext-disk", {"token_env": ""}, from_http=True)
    assert cleared["token_env"] == ""


def test_registry_local_url_gpus_lenient_and_systemd_concurrent_status(monkeypatch, tmp_path):
    # RFC1918 172.16.0.0/12 is local; cloud metadata link-local is NOT local
    assert registry._is_local_url("http://172.16.5.10:8000/v1/models") is True
    assert registry._is_local_url("http://172.31.255.1:8000") is True
    assert registry._is_local_url("http://169.254.169.254/latest") is False
    assert registry._is_local_url("https://api.openai.com/v1") is False
    assert model_tests._is_local_url("http://172.16.5.10:8000/v1/models") is True
    assert model_tests._is_local_url("http://169.254.169.254/latest") is False

    # Lenient nvidia-smi parser preserves rows with [N/A] / float values and rejects inf without OverflowError
    fake_out = (
        "0, NVIDIA GeForce RTX 3090, 21100.5, 24576, [N/A], N/A\n"
        "2, NVIDIA GeForce RTX 3090, [Not Supported], 24576, inf, 41\n"
        "bad, row, not, valid, 0, 0\n"
    )
    monkeypatch.setattr(
        registry.subprocess,
        "run",
        lambda *a, **kw: types.SimpleNamespace(stdout=fake_out, returncode=0),
    )
    parsed = registry.gpus()
    assert len(parsed) == 2
    assert parsed[0] == {"index": 0, "name": "NVIDIA GeForce RTX 3090", "used_mib": 21100, "total_mib": 24576, "util": 0, "temp": 0}
    assert parsed[1] == {"index": 2, "name": "NVIDIA GeForce RTX 3090", "used_mib": 0, "total_mib": 24576, "util": 0, "temp": 41}

    # _http_ok does NOT follow HTTP 302 redirects (SSRF protection)
    from http.server import BaseHTTPRequestHandler

    class _RedirHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()

    rsrv = ThreadingHTTPServer(("127.0.0.1", 0), _RedirHandler)
    rport = rsrv.server_address[1]
    threading.Thread(target=rsrv.serve_forever, daemon=True).start()
    try:
        assert registry._http_ok(f"http://127.0.0.1:{rport}/health", timeout=2.0) is False
    finally:
        rsrv.shutdown()
        rsrv.server_close()

    # online() handles local profile without port gracefully
    cat_noport = tmp_path / "profiles_noport.json"
    cat_noport.write_text(
        json.dumps({"policy": {"excluded_gpus": [1]}, "defaults": {}, "roles": {}, "profiles": {"noport": {"backend": "llamacpp"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat_noport)
    assert registry.online("noport") is False

    # status() marks systemd-managed active unit as running=True and probes concurrently
    cat = tmp_path / "profiles.json"
    cat.write_text(
        json.dumps(
            {
                "policy": {"excluded_gpus": [1]},
                "defaults": {},
                "roles": {"agent": "brain"},
                "profiles": {
                    "brain": {
                        "backend": "seppia",
                        "port": 8003,
                        "gpus": [0],
                        "systemd_unit": "hardpro-seppia-brain.service",
                    },
                    "helper": {"backend": "llamacpp", "port": 8010, "gpus": [0]},
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat)
    monkeypatch.setattr(registry, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")
    monkeypatch.setattr(registry, "gpus", lambda: [])
    monkeypatch.setattr(registry, "online", lambda mid: mid == "brain")
    monkeypatch.setattr(registry, "_systemd_unit_active", lambda prof: prof.get("systemd_unit") == "hardpro-seppia-brain.service")

    st = registry.status()
    by_id = {m["id"]: m for m in st["models"]}
    assert by_id["brain"]["running"] is True
    assert by_id["brain"]["state"] == "running"
    assert by_id["brain"]["online"] is True
    assert by_id["helper"]["running"] is False


def test_models_api_supports_slash_model_ids(monkeypatch, tmp_path):
    cat = tmp_path / "profiles.json"
    cat.write_text(
        json.dumps(
            {
                "policy": {"excluded_gpus": [1]},
                "defaults": {},
                "roles": {},
                "profiles": {
                    "org/model-a": {
                        "backend": "external",
                        "base": "http://127.0.0.1:9999",
                        "context": {"default": 32768, "max": 65536},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "CATALOG", cat)
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")

    app = FastAPI()
    app.include_router(models_api.router)
    cli = TestClient(app)

    r_ctx = cli.get("/api/models/context/org/model-a")
    assert r_ctx.status_code == 200
    assert r_ctx.json() == {"default": 32768, "max": 65536}

    r_fits = cli.post("/api/models/context/org/model-a/fits", json={"prompt_tokens": 1000, "max_tokens": 2000})
    assert r_fits.status_code == 200
    assert r_fits.json() == {"ok": True, "max_tokens": 2000}

    r_del = cli.delete("/api/models/profile/org/model-a")
    assert r_del.status_code == 200
    assert r_del.json() == {"dropped": "org/model-a"}

    # Member RBAC regex in agent/app.py allows slash model IDs on /context/{model:path}/fits
    from agent import app as agent_app

    assert agent_app._MODEL_FITS_PATH_RE.fullmatch("/api/models/context/org/model-a/fits") is not None
    assert agent_app._MODEL_FITS_PATH_RE.fullmatch("/api/models/profile/org/model-a") is None


def test_hub_bench_usage_tokens_shared_lock_and_clean_html(monkeypatch, tmp_path):
    monkeypatch.setattr(hub_app, "DB", tmp_path / "bench.sqlite")
    monkeypatch.setattr(hub_app, "_INITIALIZED_DBS", set())

    # 1. bench() requests include_usage & enable_thinking=false and uses usage.completion_tokens
    seen_payloads: list[dict] = []

    class _FakeResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"def f():"}}]}'
            yield 'data: {"choices":[],"usage":{"completion_tokens":40}}'
            yield "data: [DONE]"

    class _FakeCli:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, json=None, headers=None):
            seen_payloads.append(json or {})
            return _FakeResp()

    monkeypatch.setattr(hub_app.httpx, "AsyncClient", _FakeCli)
    res = asyncio.run(hub_app.bench({"id": "seppia", "base": "http://127.0.0.1:8003", "model": "qwen4", "bench": True}))
    assert res["ok"] is True
    assert res["gen_tokens"] == 40
    assert seen_payloads[0]["stream_options"] == {"include_usage": True}
    assert seen_payloads[0]["chat_template_kwargs"] == {"enable_thinking": False}

    # 2. Shared lock serializes concurrent bench and model_tests runs
    active = 0
    max_active = 0

    async def _slow_bench(target):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.05)
        active -= 1
        return {"target": target["id"], "ok": True}

    async def _slow_test_run(base, api_model, ids=None, token=""):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.05)
        active -= 1
        return {"model": api_model, "results": [], "summary": {"passed": 0, "total": 0, "wall_s": 0.05}}

    monkeypatch.setattr(hub_app, "TARGETS", [{"id": "t1", "base": "http://127.0.0.1:8003", "model": "m1", "bench": True}])
    monkeypatch.setattr(hub_app, "bench", _slow_bench)
    monkeypatch.setattr(hub_app, "_test_target", lambda m: ("m1", "http://127.0.0.1:8003", True, ""))
    monkeypatch.setattr(hub_app, "store_tests", lambda m, r: None)
    monkeypatch.setattr(hub_app.model_tests, "run", _slow_test_run)

    async def _race():
        await asyncio.gather(
            hub_app.api_bench("t1", _="admin"),
            hub_app.api_tests_run(hub_app.TestsIn(model="m1", tests=[]), _="admin"),
        )

    asyncio.run(_race())
    assert max_active == 1

    # 3. Dead HTML (#cards/#ws/#gpu Hardware) removed, online||running buttons, parseArgs, JS valid
    html = hub_app.PAGE
    assert 'id="ws"' not in html
    assert 'id="gpu"' not in html
    assert "$('cards')" not in html
    assert "(m.running || m.online)" in html
    assert "function parseArgs(" in html
    assert "spec.model_path = null" in html
    assert "Array.isArray(m.gpus)" in html

    node = shutil.which("node")
    if node:
        m = re.search(r"<script>([\s\S]*?)</script>", html)
        assert m is not None
        script_body = m.group(1).replace("__STATE__", "{}")
        proc = subprocess.run(
            [node, "-e", "const fs = require('fs'); new Function(fs.readFileSync(0, 'utf8'));"],
            input=script_body,
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr

        # Round-trip test for formatArgs / parseArgs with JSON & spaces
        m_fmt = re.search(r"(function formatArgs\([\s\S]*?\n\}\n\nfunction parseArgs\([\s\S]*?\n\})", script_body)
        assert m_fmt is not None
        rt_script = (
            m_fmt.group(1)
            + '\nconst sample = ["--chat-template-kwargs", \'{"enable_thinking": false}\', "--flag", "a b c"];'
            + '\nconst encoded = formatArgs(sample);'
            + '\nconst decoded = parseArgs(encoded);'
            + '\nif (JSON.stringify(decoded) !== JSON.stringify(sample)) { throw new Error("roundtrip mismatch: " + encoded + " vs " + JSON.stringify(decoded)); }'
        )
        rt_proc = subprocess.run([node, "-e", rt_script], text=True, capture_output=True, check=False)
        assert rt_proc.returncode == 0, rt_proc.stderr


def test_studioflow_worker_gpu1_500_and_semaphore_503(monkeypatch):
    sf = _load_script("bin/miyori-studioflow-worker.py", "_test_sf_s5")
    eng = sf._StudioFlowEngine(preferred_gpu="1", allow_gpu1=False)
    eng.studioflow_root = ROOT

    # 1x1 valid PNG
    png_b64 = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    )

    # Mock process_image raising _ConfigError (same exception _pick_device raises on GPU 1)
    def _raise_cfg(*args, **kwargs):
        raise sf._ConfigError("GPU 1 is excluded by ADR-0009")

    monkeypatch.setattr(eng, "process_image", _raise_cfg)
    handler_cls = sf._make_handler(eng, max_concurrent=1, acquire_timeout=0.05)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        r = httpx.post(
            f"http://127.0.0.1:{port}/process",
            json={"track": "realplksr", "image_b64": png_b64},
            timeout=5.0,
            trust_env=False,
        )
        assert r.status_code == 500
        assert "ADR-0009" in r.json()["error"]

        # Saturate semaphore to verify 503 busy before reading/decoding
        assert handler_cls._request_semaphore.acquire(blocking=False)
        try:
            r_busy = httpx.post(
                f"http://127.0.0.1:{port}/process",
                json={"track": "realplksr", "image_b64": png_b64},
                timeout=5.0,
                trust_env=False,
            )
            assert r_busy.status_code == 503
        finally:
            handler_cls._request_semaphore.release()
    finally:
        srv.shutdown()
        srv.server_close()


def test_bg_worker_semaphore_503():
    pytest.importorskip("numpy")
    bg = _load_script("bin/miyori-bg-worker.py", "_test_bg_s5")
    eng = bg._BgEngine(model_id="ZhengPeng7/BiRefNet", idle_seconds=300, min_free_mib=2500, preferred_gpu="cpu")
    handler_cls = bg._make_handler(eng, max_concurrent=1, acquire_timeout=0.05)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        assert handler_cls._request_semaphore.acquire(blocking=False)
        try:
            r_busy = httpx.post(
                f"http://127.0.0.1:{port}/remove-bg",
                content=base64.b64decode(
                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
                ),
                timeout=5.0,
                trust_env=False,
            )
            assert r_busy.status_code == 503
        finally:
            handler_cls._request_semaphore.release()
    finally:
        srv.shutdown()
        srv.server_close()


def test_traceproxy_aggregator_auth_strip_and_trace_proxy_honest_status(monkeypatch):
    # 1. Defaults point to :8003, not stale :8081/:8083
    assert "8081" not in aggregator.DEFAULT_UPSTREAMS
    assert "8083" not in aggregator.DEFAULT_UPSTREAMS
    assert "http://127.0.0.1:8003" in aggregator.DEFAULT_UPSTREAMS

    # 2. aggregator.passthrough strips client Authorization, Cookie, Proxy-Authorization and injects upstream token
    seen_headers: dict[str, str] = {}

    class _FakeAggCli:
        is_closed = False

        async def request(self, method, url, content=b"", headers=None, params=None):
            seen_headers.clear()
            seen_headers.update(headers or {})
            return httpx.Response(200, json={"ok": True})

        async def aclose(self):
            pass

    monkeypatch.setenv("MIYORI_TA_AUTH_TOKEN", "client-secret-leak")
    monkeypatch.setattr(aggregator, "UPSTREAMS", [{"base": "http://127.0.0.1:9444", "token": "up-tok-1"}])
    monkeypatch.setattr(aggregator, "_registry", {"m1": {"base": "http://127.0.0.1:9444", "token": "up-tok-1"}})
    monkeypatch.setattr(aggregator, "_registry_at", time.monotonic())
    monkeypatch.setattr(aggregator, "_shared_client", lambda trust_env: (_FakeAggCli(), False))

    agg_cli = TestClient(aggregator.app)
    r_pt = agg_cli.post(
        "/v1/embeddings",
        headers={
            "Authorization": "Bearer client-secret-leak",
            "Cookie": "miyori_session=secret-cookie",
            "Proxy-Authorization": "Basic leak",
        },
        json={"model": "m1", "input": "hi"},
    )
    assert r_pt.status_code == 200
    assert seen_headers.get("Authorization") == "Bearer up-tok-1"
    low_keys = {k.lower() for k in seen_headers}
    assert "cookie" not in low_keys
    assert "proxy-authorization" not in low_keys
    assert all("client-secret-leak" not in v for v in seen_headers.values())
    assert trace_proxy._is_local_url("http://169.254.169.254/latest") is False
    assert trace_proxy._is_local_url("http://172.16.1.5:8000") is True


def test_studioflow_direct_birefnet_loader_supports_relative_imports(monkeypatch, tmp_path):
    import sys

    sf = _load_script("bin/miyori-studioflow-worker.py", "_test_sf_rel_s5")
    (tmp_path / "BiRefNet_config.py").write_text(
        "class BiRefNetConfig:\n    def __init__(self, bb_pretrained=False):\n        self.bb_pretrained = bb_pretrained\n",
        encoding="utf-8",
    )
    (tmp_path / "birefnet.py").write_text(
        "from .BiRefNet_config import BiRefNetConfig\n"
        "class BiRefNet:\n"
        "    def __init__(self, cfg):\n"
        "        assert isinstance(cfg, BiRefNetConfig)\n"
        "        self.loaded_state = None\n"
        "    def load_state_dict(self, state, strict=True):\n"
        "        self.loaded_state = (state, strict)\n",
        encoding="utf-8",
    )
    (tmp_path / "model.safetensors").write_bytes(b"stub")

    fake_sf_pkg = types.ModuleType("safetensors")
    fake_sf_torch = types.ModuleType("safetensors.torch")
    fake_sf_torch.load_file = lambda path, device="cpu": {"w": 1}
    monkeypatch.setitem(sys.modules, "safetensors", fake_sf_pkg)
    monkeypatch.setitem(sys.modules, "safetensors.torch", fake_sf_torch)

    model = sf._StudioFlowEngine._load_direct_birefnet(tmp_path, object())
    assert model.loaded_state == ({"w": 1}, True)

    # 3. trace_proxy streaming returns honest upstream 429 JSON instead of HTTP 200 SSE
    class _ErrStreamResp:
        status_code = 429

        async def aread(self):
            return b'{"error":{"message":"rate limited"}}'

        async def aclose(self):
            pass

    class _FakeTpCli:
        is_closed = False

        def build_request(self, method, url, content=b"", headers=None):
            return httpx.Request(method, url, content=content, headers=headers)

        async def send(self, req, stream=False):
            return _ErrStreamResp()

        async def aclose(self):
            pass

    monkeypatch.setattr(trace_proxy, "_shared_client", lambda trust_env: (_FakeTpCli(), False))
    tp_cli = TestClient(trace_proxy.app)
    r_stream = tp_cli.post("/v1/chat/completions", json={"model": "qwen4", "stream": True, "messages": []})
    assert r_stream.status_code == 429
    assert r_stream.json()["error"]["message"] == "rate limited"
