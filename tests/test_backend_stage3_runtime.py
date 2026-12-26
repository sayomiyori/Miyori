"""Stage 3 backend runtime tests: voice turn, SSH remote helpers, 524K compaction, provider protocols, and OCR/KG/workflows."""
from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import httpx
import pytest


def test_voice_turn_unmocked_core_and_error_handling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent import app as agent_app
    from agent import core, store, voice

    monkeypatch.setattr(store, "DB", tmp_path / "voice_s3.db")
    monkeypatch.setattr(store, "_INITIALIZED_DBS", set())
    monkeypatch.setattr(core, "WORKSPACE", tmp_path / "ws")
    (tmp_path / "ws").mkdir()
    monkeypatch.setattr(core, "_mcp_ready", True)
    monkeypatch.setattr(core, "_mcp_servers", [])
    monkeypatch.setattr(core, "endpoint_info", lambda model="": ("http://127.0.0.1:1", "mock-llm", "", "local", 32768))

    async def _fake_chat_stream(messages, schema, base, name, token="", max_tokens=None, **kwargs):
        opts = core._TURN_OPTS.get() or {}
        on_c = opts.get("_on_content")
        if on_c is not None:
            await on_c("Привет из ")
            await on_c("реального run_turn.")
        return "Привет из реального run_turn.", "", [], {"prompt_tokens": 10, "completion_tokens": 6, "total_tokens": 16}

    monkeypatch.setattr(core, "_chat_stream", _fake_chat_stream)
    monkeypatch.setenv("MIYORI_ASR_BASE", "http://127.0.0.1:8193")
    monkeypatch.setenv("MIYORI_TTS_BASE", "http://127.0.0.1:8191")

    class _DownClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **kw):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "Client", _DownClient)

    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "voice_user"
    try:
        cli = TestClient(agent_app.app)
        hdr = {"X-Miyori-Request": "1"}

        # 1. ASR and TTS network outage return structured 503 instead of unhandled 500
        r_asr = cli.post("/api/voice/transcribe", content=b"audio", headers=hdr)
        assert r_asr.status_code == 503
        r_tts = cli.post("/api/voice/speak", json={"text": "test"}, headers=hdr)
        assert r_tts.status_code == 503

        # 2. Malformed JSON and non-finite speed return 400
        r_bad_json = cli.post(
            "/api/voice/speak",
            content=b"{not-json",
            headers={**hdr, "Content-Type": "application/json"},
        )
        assert r_bad_json.status_code == 400
        r_bad_spd = cli.post("/api/voice/speak", json={"text": "hi", "speed": "nan"}, headers=hdr)
        assert r_bad_spd.status_code == 400

        # 3. Oversized audio_b64 rejected with 413 before decode
        monkeypatch.setattr(agent_app, "_MAX_VOICE_AUDIO_B64_CHARS", 100)
        r_big = cli.post("/api/voice/turn", json={"audio_b64": "A" * 120}, headers=hdr)
        assert r_big.status_code == 413

        # 4. Real unmocked core.run_turn succeeds without TypeError and captures assistant_delta
        r_turn = cli.post("/api/voice/turn", json={"text": "Проверь связь", "speak": False}, headers=hdr)
        assert r_turn.status_code == 200
        data = r_turn.json()
        assert data["ok"] is True
        assert data["reply"] == "Привет из реального run_turn."
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)
