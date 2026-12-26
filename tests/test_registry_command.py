"""Tests for the generic `command` backend and JSON-aware `_health()`."""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from agent import status_report
from models import registry


def _setup_registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, data: dict) -> None:
    cat = tmp_path / "profiles.json"
    cat.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(registry, "CATALOG", cat)
    monkeypatch.setattr(registry, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(registry, "LOCK", tmp_path / "state.lock")
    monkeypatch.setattr(registry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(registry, "_health", lambda port, timeout=3.0: False)
    monkeypatch.setattr(registry, "gpus", lambda: [])


def test_command_backend_cmd_status_and_check(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    model_file = tmp_path / "model.gguf"
    model_file.write_bytes(b"ok")
    model_dir = tmp_path / "pack"
    model_dir.mkdir()

    data = {
        "policy": {"evict": True},
        "defaults": {},
        "roles": {"agent": "cmd-file"},
        "profiles": {
            "cmd-file": {
                "label": "Cmd File",
                "backend": "command",
                "bin": sys.executable,
                "model_path": str(model_file),
                "gpus": [0],
                "port": 18052,
                "n_ctx": 131072,
                "context": {"default": 131072, "max": 131072},
                "args": ["-m", "http.server", "18052"],
            },
            "cmd-dir": {
                "label": "Cmd Dir",
                "backend": "command",
                "bin": sys.executable,
                "model_path": str(model_dir),
                "gpus": [0, 2],
                "port": 18056,
                "n_ctx": 131072,
                "context": {"default": 131072, "max": 131072},
                "args": ["serve.py", "--port", "18056"],
            },
        },
    }
    _setup_registry(monkeypatch, tmp_path, data)

    profs = registry.profiles()
    assert registry._cmd(profs["cmd-file"]) == [sys.executable, "-m", "http.server", "18052"]
    assert registry._cmd(profs["cmd-dir"]) == [sys.executable, "serve.py", "--port", "18056"]

    st = registry.status()
    by_id = {m["id"]: m for m in st["models"]}
    assert by_id["cmd-file"]["startable"] is True
    assert by_id["cmd-file"]["model_exists"] is True
    assert by_id["cmd-dir"]["startable"] is True
    assert by_id["cmd-dir"]["model_exists"] is True

    chk = registry.switch_check()
    assert chk["ok"] is True
    assert chk["problems"] == []


def test_command_backend_check_reports_missing_bin_and_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data = {
        "policy": {},
        "defaults": {},
        "roles": {},
        "profiles": {
            "bad-cmd": {
                "label": "Bad Cmd",
                "backend": "command",
                "bin": str(tmp_path / "no-such-bin"),
                "model_path": str(tmp_path / "no-such-model"),
                "gpus": [0],
                "port": 18059,
                "context": {"default": 131072, "max": 131072},
                "args": [],
            }
        },
    }
    _setup_registry(monkeypatch, tmp_path, data)

    chk = registry.switch_check()
    assert chk["ok"] is False
    assert any("binary missing" in p for p in chk["problems"])
    assert any("model missing" in p for p in chk["problems"])
    with pytest.raises(registry.RegistryError, match="no command binary"):
        registry._cmd(registry.profiles()["bad-cmd"])


def test_health_respects_loaded_flag() -> None:
    state = {"body": b'{"status":"ok","loaded":false}', "code": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(state["code"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(state["body"])

        def log_message(self, format: str, *args: object) -> None:
            return

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = int(srv.server_address[1])
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        assert registry._health(port, timeout=2.0) is False

        state["body"] = b'{"status":"loading","loaded":true}'
        assert registry._health(port, timeout=2.0) is False

        state["body"] = b'{"status":"ok","loaded":true}'
        assert registry._health(port, timeout=2.0) is True

        state["body"] = b"OK"
        assert registry._health(port, timeout=2.0) is True

        state["code"] = 503
        assert registry._health(port, timeout=2.0) is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_status_report_includes_online_command_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    cards = [
        {"id": "qwen3.8-flash-next", "backend": "command", "port": 8055, "online": True},
    ]
    monkeypatch.setattr(registry, "status", lambda: {"models": cards})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.port == 8055 and request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen3.8-flash-next"}]})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(
        status_report.httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport),
    )

    lines = status_report.model_lines()
    assert any("qwen3.8-flash-next (command)" in line for line in lines)
