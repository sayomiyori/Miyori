"""Tests for Roadmap v2 Stage 4: hub resilience, PWA icons/manifest, and streaming UI contracts."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import sqlite3
import struct
import subprocess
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
        {"id": "no-model", "base": "http://127.0.0.1:19997", "bench": True},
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

    # api_bench on target missing "model" must raise 400, not KeyError
    with pytest.raises(HTTPException) as exc_no_model:
        asyncio.run(hub_app.api_bench("no-model", _="admin"))
    assert exc_no_model.value.status_code == 400

    # api_bench_all must skip targets missing "bench" or "model" cleanly
    called: list[str] = []

    async def _fake_bench(target: dict) -> dict:
        called.append(target["id"])
        return {"target": target["id"], "ok": True, "gen_tps": 42.0}

    monkeypatch.setattr(hub_app, "bench", _fake_bench)
    resp = asyncio.run(hub_app.api_bench_all(_="admin"))
    payload = json.loads(resp.body)
    assert called == ["bench-enabled"]
    assert payload["runs"][0]["target"] == "bench-enabled"


def test_hub_bench_direct_call_without_model_does_not_crash(monkeypatch, tmp_path):
    db_path = tmp_path / "bench_direct.sqlite"
    monkeypatch.setattr(hub_app, "DB", db_path)
    monkeypatch.setattr(hub_app, "_INITIALIZED_DBS", set())

    http_called = False

    class _FailIfCalledClient:
        def __init__(self, *args, **kwargs):
            nonlocal http_called
            http_called = True

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(hub_app.httpx, "AsyncClient", _FailIfCalledClient)

    res = asyncio.run(hub_app.bench({"id": "no-model", "base": "http://127.0.0.1:19999", "bench": True}))
    assert res["target"] == "no-model"
    assert res["ok"] is False
    assert "model" in res["error"].lower()
    assert http_called is False

    con = sqlite3.connect(db_path)
    try:
        row = con.execute("SELECT target, model, ok, err FROM runs WHERE target = ?", ("no-model",)).fetchone()
    finally:
        con.close()
    assert row is not None
    assert row[0] == "no-model"
    assert row[1] == ""
    assert row[2] == 0
    assert "model" in (row[3] or "").lower()


def test_hub_html_protects_dirty_forms_and_bench_button():
    html = hub_app.PAGE
    assert "dirtyModelIds" in html
    assert "rolesDirty" in html
    assert "isEditingIn" in html
    assert "setInterval(() => loadModels({fromTimer: true}), 30000);" in html
    assert "if (d === false)" in html
    assert "finally {" in html
    assert "btn.disabled = false;" in html

    # Validate inline script syntax if Node is installed
    node = shutil.which("node")
    if node:
        match = re.search(r"<script>([\s\S]*?)</script>", html)
        assert match is not None
        script_body = match.group(1).replace("__STATE__", "{}")
        proc = subprocess.run(
            [node, "-e", "const fs = require('fs'); new Function(fs.readFileSync(0, 'utf8'));"],
            input=script_body,
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        assert proc.returncode == 0, f"Hub inline JS syntax error: {proc.stderr}"


def test_streaming_markdown_commonmark_behavior():
    node = shutil.which("node")
    if not node:
        pytest.skip("node binary is not available")
    ts_path = (ROOT / "web" / "src" / "lib" / "streaming-markdown.ts").resolve().as_uri()
    script = f"""
import assert from "node:assert/strict";
import {{ splitStreamingMarkdownBlocks, closeOpenMarkdown }} from {json.dumps(ts_path)};

// 1. Inline triple-backticks at line start must NOT open a fenced code block
{{
  const doc = "```inline``` text\\n\\nSecond paragraph";
  const split = splitStreamingMarkdownBlocks(doc);
  assert.deepEqual(split.completed, ["```inline``` text"]);
  assert.equal(split.active, "Second paragraph");
  assert.equal(closeOpenMarkdown("```inline``` text"), "```inline``` text");
}}

// 2. 4-backtick fence containing 3-backtick inner code (unclosed and closed)
{{
  const unclosed = "````md\\n```js\\nconst x = 1;\\n```\\n\\nstill inside";
  const splitUnclosed = splitStreamingMarkdownBlocks(unclosed);
  assert.deepEqual(splitUnclosed.completed, []);
  assert.equal(splitUnclosed.active, unclosed);
  assert.equal(closeOpenMarkdown(unclosed), unclosed + "\\n````");

  const closed = "````md\\n```js\\nconst x = 1;\\n```\\n````\\n\\nAfter fence";
  const splitClosed = splitStreamingMarkdownBlocks(closed);
  assert.deepEqual(splitClosed.completed, ["````md\\n```js\\nconst x = 1;\\n```\\n````"]);
  assert.equal(splitClosed.active, "After fence");
  assert.equal(closeOpenMarkdown(closed), closed);
}}

// 3. Tilde ~~~ fence (unclosed and closed)
{{
  const unclosed = "~~~yaml\\na: 1\\n\\nb: 2";
  assert.deepEqual(splitStreamingMarkdownBlocks(unclosed).completed, []);
  assert.equal(closeOpenMarkdown(unclosed), unclosed + "\\n~~~");

  const closed = "~~~yaml\\na: 1\\n~~~\\n\\nTail";
  const split = splitStreamingMarkdownBlocks(closed);
  assert.deepEqual(split.completed, ["~~~yaml\\na: 1\\n~~~"]);
  assert.equal(split.active, "Tail");
  assert.equal(closeOpenMarkdown(closed), closed);
}}

// 4. Tab-indented triple backticks must NOT open a fence (CommonMark 4.5)
{{
  const tabDoc = "\\t```js\\n\\nParagraph after indented code";
  const split = splitStreamingMarkdownBlocks(tabDoc);
  assert.deepEqual(split.completed, ["\\t```js"]);
  assert.equal(split.active, "Paragraph after indented code");
  assert.equal(closeOpenMarkdown("\\t```js"), "\\t```js`");
}}

// 5. Multiline reference link definition keeps entire document unsplit
{{
  const refDoc = "[spec]:\\n  https://example.com\\n\\nRead [spec].";
  const split = splitStreamingMarkdownBlocks(refDoc);
  assert.deepEqual(split.completed, []);
  assert.equal(split.active, refDoc);
}}

// 6. Ordered list across blank lines stays joined
{{
  const listDoc = "1. First\\n\\n2. Second\\n\\n3. Third";
  const split = splitStreamingMarkdownBlocks(listDoc);
  assert.deepEqual(split.completed, []);
  assert.equal(split.active, listDoc);
}}

console.log("STREAMING_MARKDOWN_OK");
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", script],
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STREAMING_MARKDOWN_OK" in proc.stdout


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
    assert "function isClosingFence(" in sm_src

    md_src = (ROOT / "web" / "src" / "components" / "MarkdownView.tsx").read_text(encoding="utf-8")
    assert "const REMARK_PLUGINS = [remarkGfm];" in md_src
    assert "next/dynamic" in md_src
    assert "React.memo" in md_src
    assert "splitStreamingMarkdownBlocks" in md_src

    chat_src = (ROOT / "web" / "src" / "components" / "ChatView.tsx").read_text(encoding="utf-8")
    assert "useSyncExternalStore" in chat_src
    assert "miyori-msg-deferred" in chat_src
    assert "!isStreaming && regularTools.length > 0" in chat_src
    assert "EMPTY_STRING_ARRAY" in chat_src
    assert "stableCreatedFilePaths" in chat_src
    assert "@assistant-ui/react" not in chat_src

    shell_src = (ROOT / "web" / "src" / "components" / "AppShell.tsx").read_text(encoding="utf-8")
    stream_hook_src = (ROOT / "web" / "src" / "hooks" / "useChatStream.ts").read_text(encoding="utf-8")
    shell_and_stream = shell_src + "\n" + stream_hook_src
    assert "sawTerminalEvent" in shell_and_stream
    assert "httpRejected" in shell_and_stream
    assert "baseMsgCount" in shell_and_stream
    assert "startRun" in shell_and_stream
    assert "reconcileInterruptedTurn" in shell_and_stream
    assert "visibilitychange" in shell_src
    assert "BroadcastChannel" in shell_src
    assert "workspaceError" in shell_src

    holo_src = (ROOT / "web" / "src" / "components" / "HoloProgressBar.tsx").read_text(encoding="utf-8")
    assert "stateRef.current.pauseNow = null;" in holo_src
    assert "if (reduced || stateRef.current?.paused) snapToTarget();" in holo_src

    i18n_src = (ROOT / "web" / "src" / "lib" / "i18n.ts").read_text(encoding="utf-8")
    assert 'editResend: "Вставить в ввод"' in i18n_src
    assert 'editResend: "Copy to input"' in i18n_src
