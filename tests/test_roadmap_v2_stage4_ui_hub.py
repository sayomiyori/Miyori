"""Tests for Roadmap v2 Stage 4: hub resilience, PWA icons/manifest, and streaming UI contracts."""
from __future__ import annotations

import asyncio
import json
import struct
from pathlib import Path

import pytest
from fastapi import HTTPException

import hub.app as hub_app

ROOT = Path(__file__).resolve().parent.parent


def _read_png_dimensions(path: Path) -> tuple[int, int]:
    raw = path.read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", f"{path} is not a valid PNG"
    width, height = struct.unpack(">II", raw[16:24])
    return width, height


def test_hub_probe_and_bench_handle_optional_target_keys(monkeypatch, tmp_path):
    monkeypatch.setattr(hub_app, "DB", tmp_path / "bench.sqlite")
    monkeypatch.setattr(hub_app, "_INITIALIZED_DBS", set())

    custom_targets = [
        {"id": "minimal-no-kind", "base": "http://127.0.0.1:19999", "model": "demo"},
        {"id": "bench-enabled", "base": "http://127.0.0.1:19998", "model": "demo2", "bench": True},
    ]
    monkeypatch.setattr(hub_app, "TARGETS", custom_targets)

    # probe() must not raise KeyError when optional keys like "kind" or "bench" are absent
    class _DummyResp:
        status_code = 200

        def json(self):
            return {"data": [{"id": "demo"}]}

    class _DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            return _DummyResp()

    monkeypatch.setattr(hub_app.httpx, "AsyncClient", _DummyClient)

    info = asyncio.run(hub_app.probe(custom_targets[0]))
    assert info["id"] == "minimal-no-kind"
    assert info["kind"] == "custom"
    assert info["bench"] is False
    assert info["online"] is True

    # api_bench on target missing "bench" must raise 404, not KeyError
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(hub_app.api_bench("minimal-no-kind", _="admin"))
    assert exc_info.value.status_code == 404

    # api_bench_all must skip targets missing "bench" cleanly
    called: list[str] = []

    async def _fake_bench(target: dict) -> dict:
        called.append(target["id"])
        return {"target": target["id"], "ok": True, "gen_tps": 42.0}

    monkeypatch.setattr(hub_app, "bench", _fake_bench)
    resp = asyncio.run(hub_app.api_bench_all(_="admin"))
    payload = json.loads(resp.body)
    assert called == ["bench-enabled"]
    assert payload["runs"][0]["target"] == "bench-enabled"


def test_hub_html_protects_dirty_forms_and_bench_button():
    html = hub_app.PAGE
    assert "modelsDirty" in html
    assert "rolesDirty" in html
    assert "isEditingIn" in html
    assert "setInterval(() => loadModels(true), 30000);" in html
    assert "finally {" in html
    assert "btn.disabled = false;" in html


def test_pwa_png_icons_and_single_canonical_manifest():
    icon_192 = ROOT / "web" / "public" / "icon-192.png"
    icon_512 = ROOT / "web" / "public" / "icon-512.png"
    assert _read_png_dimensions(icon_192) == (192, 192)
    assert _read_png_dimensions(icon_512) == (512, 512)

    # Duplicate static manifest must be removed in favor of /api/manifest
    assert not (ROOT / "web" / "public" / "manifest.json").exists()

    manifest_src = (ROOT / "web" / "src" / "app" / "api" / "manifest" / "route.ts").read_text(encoding="utf-8")
    assert "/icon-192.png" in manifest_src
    assert "/icon-512.png" in manifest_src
    assert 'sizes: "192x192"' in manifest_src
    assert 'sizes: "512x512"' in manifest_src


def test_stage4_frontend_streaming_and_reconnect_contracts():
    sm_src = (ROOT / "web" / "src" / "lib" / "streaming-markdown.ts").read_text(encoding="utf-8")
    assert "export function splitStreamingMarkdownBlocks(" in sm_src

    md_src = (ROOT / "web" / "src" / "components" / "MarkdownView.tsx").read_text(encoding="utf-8")
    assert "const REMARK_PLUGINS = [remarkGfm];" in md_src
    assert "next/dynamic" in md_src
    assert "React.memo" in md_src
    assert "splitStreamingMarkdownBlocks" in md_src

    chat_src = (ROOT / "web" / "src" / "components" / "ChatView.tsx").read_text(encoding="utf-8")
    assert "useSyncExternalStore" in chat_src
    assert "miyori-msg-deferred" in chat_src
    assert "!isStreaming && regularTools.length > 0" in chat_src

    shell_src = (ROOT / "web" / "src" / "components" / "AppShell.tsx").read_text(encoding="utf-8")
    assert "sawTerminalEvent" in shell_src
    assert "reconcileInterruptedTurn" in shell_src
    assert "visibilitychange" in shell_src
    assert "BroadcastChannel" in shell_src
    assert "workspaceError" in shell_src

    i18n_src = (ROOT / "web" / "src" / "lib" / "i18n.ts").read_text(encoding="utf-8")
    assert 'editResend: "Вставить в ввод"' in i18n_src
    assert 'editResend: "Copy to input"' in i18n_src
