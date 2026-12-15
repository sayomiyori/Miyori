"""Unit tests for config.mcp.miyori_mcp.comfy_srv against a mock media router and direct ComfyUI."""
from __future__ import annotations

import base64
import importlib
import json
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

PNG_BYTES = b"\x89PNG\r\n\x1a\nfake-png-payload"
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42fake-mp4-payload"


def _load_comfy_srv(monkeypatch: pytest.MonkeyPatch, workspace: Path, out_dir: Path, wf_dir: Path):
    """Import comfy_srv with a lightweight mcp.server.fastmcp stub (host venv omits mcp)."""
    monkeypatch.setenv("WORKSPACE", str(workspace))
    monkeypatch.setenv("COMFY_OUTPUT_DIR", str(out_dir))
    monkeypatch.setenv("COMFY_WORKFLOW_DIR", str(wf_dir))

    class _FakeImage:
        def __init__(self, data: bytes, format: str = "png") -> None:
            self.data = data
            self.format = format

    class _FakeFastMCP:
        def __init__(self, name: str, **kwargs) -> None:
            self.name = name
            self.kwargs = kwargs

        def tool(self):
            def _dec(fn):
                return fn

            return _dec

        def run(self, **kwargs) -> None:
            return None

    mcp_mod = types.ModuleType("mcp")
    srv_mod = types.ModuleType("mcp.server")
    fast_mod = types.ModuleType("mcp.server.fastmcp")
    fast_mod.FastMCP = _FakeFastMCP  # type: ignore[attr-defined]
    fast_mod.Image = _FakeImage  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "mcp", mcp_mod)
    monkeypatch.setitem(sys.modules, "mcp.server", srv_mod)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fast_mod)

    pkg_root = Path(__file__).resolve().parents[1] / "config" / "mcp"
    monkeypatch.syspath_prepend(str(pkg_root))
    sys.modules.pop("miyori_mcp.comfy_srv", None)
    sys.modules.pop("miyori_mcp.common", None)
    mod = importlib.import_module("miyori_mcp.comfy_srv")
    monkeypatch.setattr(mod, "OUT_DIR", out_dir)
    monkeypatch.setattr(mod, "DEFAULT_WORKSPACE", workspace)
    monkeypatch.setattr(mod, "WORKFLOW_DIR", wf_dir)
    return mod


def _start_server(handler_cls):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1]


def test_normalize_minimax_frames(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    srv_mod = _load_comfy_srv(monkeypatch, tmp_path / "ws", tmp_path / "out", tmp_path / "wf")
    assert srv_mod._normalize_minimax_frames(10) == 22
    assert srv_mod._normalize_minimax_frames(39) == 39
    assert (srv_mod._normalize_minimax_frames(48) - 5) % 17 == 0
    assert srv_mod._normalize_minimax_frames(73) == 73
    assert (srv_mod._normalize_minimax_frames(81) - 5) % 17 == 0


def test_comfy_srv_router_endpoints(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    wf_dir = tmp_path / "wf"
    ws.mkdir()
    wf_dir.mkdir()
    (wf_dir / "custom.json").write_text(
        json.dumps({"1": {"class_type": "CLIPTextEncode", "inputs": {"text": "__PROMPT__"}}}),
        encoding="utf-8",
    )

    state = {"active_profile": "daily", "requests": []}

    class MockRouter(BaseHTTPRequestHandler):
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
            parsed = urlsplit(self.path)
            if parsed.path == "/health":
                self._send_json(
                    200,
                    {
                        "status": "ready",
                        "active_profile": state["active_profile"],
                        "always_on_healthy": True,
                        "backends": {"http://127.0.0.1:8182": {"healthy": True}},
                    },
                )
                return
            if parsed.path == "/v1/profile":
                self._send_json(
                    200,
                    {
                        "active_profile": state["active_profile"],
                        "available_profiles": ["daily", "tela-full", "comfy"],
                    },
                )
                return
            if parsed.path == "/v1/videos/vid-42/content":
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(MP4_BYTES)))
                self.end_headers()
                self.wfile.write(MP4_BYTES)
                return
            if parsed.path == "/view":
                qs = parse_qs(parsed.query)
                fname = (qs.get("filename") or [""])[0]
                blob = MP4_BYTES if fname.endswith(".mp4") else PNG_BYTES
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            state["requests"].append((self.path, body))
            if self.path == "/v1/profile":
                state["active_profile"] = body["profile"]
                self._send_json(200, {"status": "ok", "active_profile": state["active_profile"]})
                return
            if self.path == "/v1/images/generations":
                if body.get("model") == "z-image-turbo":
                    self._send_json(
                        200,
                        {
                            "prompt_id": "p-img-1",
                            "outputs": {"8": {"images": [{"filename": "zimg_001.png"}]}},
                        },
                    )
                else:
                    self._send_json(
                        200,
                        {"data": [{"b64_png": base64.b64encode(PNG_BYTES).decode("ascii")}]},
                    )
                return
            if self.path == "/v1/videos":
                if body.get("model") == "wan2.2-a14b":
                    self._send_json(
                        200,
                        {
                            "prompt_id": "p-vid-1",
                            "outputs": {"14": {"videos": [{"filename": "wan_001.mp4"}]}},
                        },
                    )
                else:
                    self._send_json(
                        200,
                        {"id": "vid-42", "status": "completed", "content_path": "/v1/videos/vid-42/content"},
                    )
                return
            if self.path == "/v1/images/upscale":
                self._send_json(
                    200,
                    {"b64_png": base64.b64encode(PNG_BYTES).decode("ascii"), "width": 2048, "height": 2048},
                )
                return
            self.send_response(404)
            self.end_headers()

    srv, port = _start_server(MockRouter)
    try:
        mod = _load_comfy_srv(monkeypatch, ws, out_dir, wf_dir)
        monkeypatch.setattr(mod, "COMFY_URL", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(mod, "PUBLIC_BASE", f"http://127.0.0.1:{port}/view")
        monkeypatch.setattr(mod, "COMFY_MODE", "auto")

        st = json.loads(mod.comfy_status())
        assert st["ok"] is True and st["mode"] == "router" and st["active_profile"] == "daily"

        sw = json.loads(mod.comfy_status(switch_profile="comfy"))
        assert sw["ok"] is True and sw["active_profile"] == "comfy"

        wf = json.loads(mod.comfy_workflows())
        assert wf["ok"] is True and wf["workflows"] == ["custom.json"]
        assert "flux2-klein" in wf["router_models"]["image"]

        img1 = mod.gen_image("espresso cup", negative_prompt="blur", seed=42)
        assert isinstance(img1, list) and img1[0].data == PNG_BYTES

        img2 = mod.gen_image("espresso cup", model="z-image-turbo", steps=8, seed=42)
        assert isinstance(img2, list) and img2[0].data == PNG_BYTES

        vid1 = json.loads(mod.gen_video("steam rising", model="minimax-h3", frames=40, width=1280, height=720, seed=42))
        assert vid1["ok"] is True and vid1["frames"] == 39
        assert (ws / "media" / "minimax-h3_vid-42.mp4").read_bytes() == MP4_BYTES
        minimax_req = next(body for path, body in state["requests"] if path == "/v1/videos" and body.get("model") == "minimax-h3")
        assert minimax_req["width"] == 1280 and minimax_req["height"] == 704

        vid2 = json.loads(mod.gen_video("steam rising", model="wan2.2-a14b", frames=49, seed=42))
        assert vid2["ok"] is True and vid2["files"][0]["workspace_path"] == "media/wan_001.mp4"
        assert (ws / "media" / "wan_001.mp4").read_bytes() == MP4_BYTES

        in_img = ws / "sample.png"
        in_img.write_bytes(PNG_BYTES)
        up = mod.upscale_image("sample.png", model="pulse2x", scale=2)
        assert isinstance(up, list) and up[0].data == PNG_BYTES
        assert (out_dir / "sample_pulse2x_x2.png").read_bytes() == PNG_BYTES

        assert any(
            path == "/v1/images/generations" and body.get("negative_prompt") == "blur"
            for path, body in state["requests"]
        )
    finally:
        srv.shutdown()
        srv.server_close()


def test_comfy_srv_direct_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class MockDirectComfy(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            if self.path == "/health":
                self.send_response(404)
                self.end_headers()
                return
            if self.path == "/queue":
                body = json.dumps({"queue_running": [], "queue_pending": []}).encode("utf-8")
            elif self.path == "/system_stats":
                body = json.dumps(
                    {"devices": [{"name": "cuda:0 RTX 3090", "vram_total": 100, "vram_free": 90}]}
                ).encode("utf-8")
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, port = _start_server(MockDirectComfy)
    try:
        mod = _load_comfy_srv(monkeypatch, tmp_path / "ws", tmp_path / "out", tmp_path / "wf")
        monkeypatch.setattr(mod, "COMFY_URL", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(mod, "COMFY_MODE", "auto")

        st = json.loads(mod.comfy_status())
        assert st["ok"] is True and st["mode"] == "direct"
        assert st["devices"][0]["name"] == "cuda:0 RTX 3090"
    finally:
        srv.shutdown()
        srv.server_close()
