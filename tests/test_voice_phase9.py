"""Phase 9 tests: Voice ASR/TTS adapter, latency metrics, and /api/voice/* endpoints."""

from __future__ import annotations

import base64
from pathlib import Path

from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import store as agent_store
from agent import voice


def test_voice_status_and_unconfigured_errors(monkeypatch) -> None:
    monkeypatch.delenv("MIYORI_ASR_BASE", raising=False)
    monkeypatch.delenv("MIYORI_TTS_BASE", raising=False)
    st = voice.voice_status()
    assert st["ok"] is True
    assert st["asr_configured"] is False
    assert st["tts_configured"] is False
    assert st["browser_fallback"] is True

    r_asr = voice.transcribe_audio(b"RIFF....", "test.wav")
    assert r_asr["ok"] is False and "not configured" in r_asr["error"]

    r_tts = voice.synthesize_speech("Hello")
    assert r_tts["ok"] is False and "not configured" in r_tts["error"]


def test_voice_split_sentences_and_http_adapters(monkeypatch) -> None:
    import httpx

    chunks = voice.split_sentences("First sentence! Second question? Third statement.")
    assert chunks == ["First sentence!", "Second question?", "Third statement."]

    monkeypatch.setenv("MIYORI_ASR_BASE", "http://127.0.0.1:8190")
    monkeypatch.setenv("MIYORI_TTS_BASE", "http://127.0.0.1:8191")

    class _FakeResp:
        def __init__(self, status_code: int, payload=None, content: bytes = b""):
            self.status_code = status_code
            self._payload = payload
            self.content = content
            self.text = ""

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **_kwargs):
            if "transcriptions" in url:
                return _FakeResp(200, {"text": "Сколько сейчас времени?"}, b"{}")
            return _FakeResp(200, None, b"ID3-MP3-AUDIO")

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    asr = voice.transcribe_audio(b"audio-bytes", "mic.webm", language="ru")
    assert asr["ok"] is True
    assert asr["text"] == "Сколько сейчас времени?"
    assert asr["asr_ms"] >= 0.0

    tts = voice.synthesize_speech("Сейчас 11:45.", response_format="mp3")
    assert tts["ok"] is True
    assert tts["audio"] == b"ID3-MP3-AUDIO"
    assert tts["media_type"] == "audio/mpeg"
    assert tts["tts_ms"] >= 0.0


def test_voice_api_endpoints_and_turn_through_core(tmp_path: Path, monkeypatch) -> None:
    import httpx

    monkeypatch.setattr(agent_store, "DB", tmp_path / "voice.db")
    monkeypatch.setenv("MIYORI_ASR_BASE", "http://127.0.0.1:8190")
    monkeypatch.setenv("MIYORI_TTS_BASE", "http://127.0.0.1:8191")

    class _FakeResp:
        def __init__(self, payload=None, content: bytes = b""):
            self.status_code = 200
            self._payload = payload
            self.content = content
            self.text = ""

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **_kwargs):
            if "transcriptions" in url:
                return _FakeResp({"text": "Привет, проверь статус"}, b"{}")
            return _FakeResp(None, b"MP3BYTES")

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    called: list[str] = []

    async def _fake_run_turn(sid, text, emit, **_kwargs):
        called.append(f"{sid}:{text}")
        await emit({"type": "delta", "text": "Всё работает штатно. Инструменты готовы."})

    monkeypatch.setattr(agent_app.core, "run_turn", _fake_run_turn)
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "qa_voice"
    try:
        client = TestClient(agent_app.app)

        st = client.get("/api/voice/status")
        assert st.status_code == 200 and st.json()["asr_configured"] is True

        tr = client.post(
            "/api/voice/transcribe?filename=mic.webm",
            content=b"webm-bytes",
            headers={"Content-Type": "audio/webm", "X-Miyori-Request": "1"},
        )
        assert tr.status_code == 200 and tr.json()["text"] == "Привет, проверь статус"

        sp = client.post(
            "/api/voice/speak",
            json={"text": "Тестовый ответ"},
            headers={"X-Miyori-Request": "1"},
        )
        assert sp.status_code == 200 and sp.content == b"MP3BYTES"
        assert "x-miyori-tts-ms" in sp.headers

        turn = client.post(
            "/api/voice/turn",
            json={
                "audio_b64": base64.b64encode(b"webm-bytes").decode("ascii"),
                "speak": True,
            },
            headers={"X-Miyori-Request": "1"},
        )
        assert turn.status_code == 200
        data = turn.json()
        assert data["ok"] is True
        assert data["transcript"] == "Привет, проверь статус"
        assert data["reply"] == "Всё работает штатно. Инструменты готовы."
        assert base64.b64decode(data["audio_b64"]) == b"MP3BYTES"
        assert data["metrics"]["ttfa_ms"] < 2000.0
        assert len(called) == 1
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)
