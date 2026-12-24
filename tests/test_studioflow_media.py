"""Tests for StudioFlow-2K worker and /api/media/studioflow* routes."""
from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import importlib.util
from io import BytesIO
import json
from pathlib import Path
import threading
import types

from fastapi.testclient import TestClient
import pytest

# Minimal valid 1x1 red PNG
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)


def _png_bytes() -> bytes:
    return _PNG_1X1


def _client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setenv("MIYORI_USER", "tester")
    monkeypatch.setenv("MIYORI_PASS", "test-pass")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))

    from agent import app as agent_app, core, store

    importlib.reload(store)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return TestClient(agent_app.app)


def _start_mock_worker(handler_cls: type[BaseHTTPRequestHandler]):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1]


def test_studioflow_status_and_batch_routes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out_png = _png_bytes()
    out_b64 = base64.b64encode(out_png).decode("ascii")
    seen_payloads: list[dict] = []
    state = {"fail_mode": False}

    class MockWorker(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: dict) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(200, {
                    "ok": True,
                    "tracks": ["realplksr", "dat2_bf16", "dat2_iclight_studio", "kandinsky_hybrid"],
                    "device": "cuda:2",
                    "loaded_track": "dat2_iclight_studio",
                })
                return
            self._send_json(404, {"ok": False})

        def do_POST(self) -> None:
            if self.path != "/process":
                self._send_json(404, {"ok": False})
                return
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen_payloads.append(body)
            if state["fail_mode"]:
                self._send_json(500, {"ok": False, "error": "mock gpu failure"})
                return
            self._send_json(200, {
                "ok": True,
                "track": body["track"],
                "device": "cuda:2",
                "b64_png": out_b64,
                "src_size": [32, 32],
                "out_size": [64, 64],
                "deskew_angle_deg": 1.25,
                "elapsed_sec": 0.42,
                "mean_delta_e": 2.1,
                "max_delta_e": 4.8,
            })

    srv, port = _start_mock_worker(MockWorker)
    try:
        client = _client(monkeypatch, tmp_path)
        auth = ("tester", "test-pass")
        hdr = {"X-Miyori-Request": "1"}
        monkeypatch.setenv("MIYORI_STUDIOFLOW_WORKER_URL", f"http://127.0.0.1:{port}")

        r_status = client.get("/api/media/studioflow/status", auth=auth)
        assert r_status.status_code == 200
        assert r_status.json()["online"] is True
        assert r_status.json()["device"] == "cuda:2"

        media_dir = tmp_path / "workspace" / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        (media_dir / "sku_01.png").write_bytes(_png_bytes())

        in_b64 = base64.b64encode(_png_bytes()).decode("ascii")
        r_batch = client.post(
            "/api/media/studioflow",
            auth=auth,
            headers=hdr,
            json={
                "source_images": [
                    "api/media/file/sku_01.png",
                    f"data:image/png;base64,{in_b64}",
                ],
                "track": "dat2_iclight_studio",
                "target_size": 2048,
                "matting": "birefnet",
                "auto_level": True,
                "light_mix": 0.45,
                "occupancy": 0.82,
                "add_contact_shadow": True,
            },
        )
        assert r_batch.status_code == 200
        data = r_batch.json()
        assert data["ok"] is True
        assert len(data["items"]) == 2
        assert data["items"][0]["out_size"] == [64, 64]
        assert data["items"][0]["mean_delta_e"] == 2.1
        assert data["items"][0]["deskew_angle_deg"] == 1.25
        assert len(seen_payloads) == 2

        listed = {i["name"] for i in client.get("/api/media", auth=auth).json()["items"]}
        for item in data["items"]:
            assert item["name"] in listed

        # Validation guards
        assert client.post(
            "/api/media/studioflow", auth=auth, headers=hdr, json={"source_images": []}
        ).status_code == 400
        assert client.post(
            "/api/media/studioflow",
            auth=auth,
            headers=hdr,
            json={"source_images": ["api/media/file/sku_01.png"], "track": "unknown_track"},
        ).status_code == 400
        assert client.post(
            "/api/media/studioflow",
            auth=auth,
            headers=hdr,
            json={"source_images": ["api/media/file/../../secret.txt"]},
        ).status_code == 404
        assert client.post(
            "/api/media/studioflow",
            auth=auth,
            headers=hdr,
            json={"source_images": ["/etc/passwd"]},
        ).status_code == 400

        # Worker error -> 502
        state["fail_mode"] = True
        assert client.post(
            "/api/media/studioflow",
            auth=auth,
            headers=hdr,
            json={"source_images": ["api/media/file/sku_01.png"]},
        ).status_code == 502
    finally:
        srv.shutdown()
        srv.server_close()

    # Unreachable worker -> status online=False, process -> 503
    monkeypatch.setenv("MIYORI_STUDIOFLOW_WORKER_URL", "http://127.0.0.1:1")
    r_down = client.get("/api/media/studioflow/status", auth=auth)
    assert r_down.status_code == 200
    assert r_down.json()["online"] is False
    assert client.post(
        "/api/media/studioflow",
        auth=auth,
        headers=hdr,
        json={"source_images": ["api/media/file/sku_01.png"]},
    ).status_code == 503


def test_studioflow_worker_gpu_policy_and_http() -> None:
    worker_path = Path(__file__).resolve().parents[1] / "bin" / "miyori-studioflow-worker.py"
    spec = importlib.util.spec_from_file_location("miyori_studioflow_worker", worker_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    fake_cuda = types.SimpleNamespace(
        is_available=lambda: True,
        device_count=lambda: 3,
        mem_get_info=lambda idx: {
            0: (1024 * 1024 * 1024, 24 * 1024**3),
            1: (23 * 1024 * 1024 * 1024, 24 * 1024**3),  # Most free, but GPU 1 must be skipped!
            2: (8 * 1024 * 1024 * 1024, 24 * 1024**3),
        }[idx],
    )
    fake_torch = types.SimpleNamespace(cuda=fake_cuda)

    assert mod._pick_device(fake_torch, "auto", min_free_mib=2500) == "cuda:2"
    assert mod._pick_device(fake_torch, "2", min_free_mib=2500) == "cuda:2"
    with pytest.raises(ValueError, match="ADR-0009"):
        mod._pick_device(fake_torch, "1", min_free_mib=2500)

    engine = mod._StudioFlowEngine(preferred_gpu="2")
    srv, port = _start_mock_worker(mod._make_handler(engine))
    try:
        import httpx

        with httpx.Client(timeout=5.0, trust_env=False) as c:
            h = c.get(f"http://127.0.0.1:{port}/health")
            assert h.status_code == 200
            assert "dat2_iclight_studio" in h.json()["tracks"]

            bad = c.post(
                f"http://127.0.0.1:{port}/process",
                json={"track": "bogus", "image_b64": base64.b64encode(_png_bytes()).decode("ascii")},
            )
            assert bad.status_code == 400
    finally:
        srv.shutdown()
        srv.server_close()
