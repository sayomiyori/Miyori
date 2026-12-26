"""Phase 9 Voice & Audio adapter (OpenAI-compatible ASR & TTS + latency budget)."""

from __future__ import annotations

import math
import mimetypes
import os
import re
import time
from typing import Any

import httpx

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def _is_local_url(url: str) -> bool:
    from . import security

    return security.is_local_url(url)


def _timeout() -> float:
    try:
        return max(5.0, float(os.environ.get("MIYORI_VOICE_TIMEOUT", "60") or "60"))
    except ValueError:
        return 60.0


def _asr_base() -> str:
    return (os.environ.get("MIYORI_ASR_BASE") or "").strip().rstrip("/")


def _tts_base() -> str:
    return (os.environ.get("MIYORI_TTS_BASE") or "").strip().rstrip("/")


def voice_status() -> dict[str, Any]:
    """Return configured ASR/TTS capabilities and browser fallback availability."""
    asr_base = _asr_base()
    tts_base = _tts_base()
    return {
        "ok": True,
        "asr_configured": bool(asr_base),
        "tts_configured": bool(tts_base),
        "asr_model": (os.environ.get("MIYORI_ASR_MODEL") or "qwen3-asr").strip(),
        "tts_model": (os.environ.get("MIYORI_TTS_MODEL") or "qwen3-tts").strip(),
        "tts_voice": (os.environ.get("MIYORI_TTS_VOICE") or "alloy").strip(),
        "browser_fallback": True,
    }


def split_sentences(text: str, max_chunk_chars: int = 320) -> list[str]:
    """Split assistant text into short sentence chunks for low TTFA streaming TTS."""
    clean = re.sub(r"```[\s\S]*?```", " ", text or "")
    clean = re.sub(r"[#*_`>|]+", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean:
        return []
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(clean) if p.strip()]
    out: list[str] = []
    for part in parts:
        if len(part) <= max_chunk_chars:
            out.append(part)
        else:
            for i in range(0, len(part), max_chunk_chars):
                chunk = part[i : i + max_chunk_chars].strip()
                if chunk:
                    out.append(chunk)
    return out


def transcribe_audio(
    audio_bytes: bytes,
    filename: str = "audio.webm",
    *,
    language: str = "",
) -> dict[str, Any]:
    """Transcribe audio via OpenAI-compatible ``/v1/audio/transcriptions``."""
    base = _asr_base()
    if not base:
        return {"ok": False, "error": "MIYORI_ASR_BASE is not configured"}
    if not audio_bytes:
        return {"ok": False, "error": "audio payload is empty"}

    endpoint = base if base.endswith("/audio/transcriptions") else (
        f"{base}/audio/transcriptions" if base.endswith("/v1") else f"{base}/v1/audio/transcriptions"
    )
    model = (os.environ.get("MIYORI_ASR_MODEL") or "qwen3-asr").strip()
    key = (os.environ.get("MIYORI_ASR_KEY") or "").strip()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    mime = mimetypes.guess_type(filename)[0] or "audio/webm"
    data: dict[str, str] = {"model": model}
    if language.strip():
        data["language"] = language.strip()

    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=_timeout(), trust_env=not _is_local_url(endpoint)) as client:
            resp = client.post(
                endpoint,
                files={"file": (filename or "audio.webm", audio_bytes, mime)},
                data=data,
                headers=headers,
            )
    except httpx.HTTPError as exc:
        asr_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {"ok": False, "error": f"ASR service unavailable: {type(exc).__name__}: {exc}", "asr_ms": asr_ms}
    asr_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if resp.status_code >= 400:
        return {"ok": False, "error": f"ASR HTTP {resp.status_code}: {resp.text[:300]}", "asr_ms": asr_ms}
    try:
        body = resp.json() if resp.content else {}
    except ValueError as exc:
        return {"ok": False, "error": f"ASR returned invalid JSON: {exc}", "asr_ms": asr_ms}
    text = str(body.get("text") or "").strip() if isinstance(body, dict) else ""
    return {"ok": True, "text": text, "asr_ms": asr_ms, "model": model}


def synthesize_speech(
    text: str,
    *,
    voice: str = "",
    response_format: str = "mp3",
    speed: float = 1.0,
) -> dict[str, Any]:
    """Synthesize speech via OpenAI-compatible ``/v1/audio/speech``."""
    base = _tts_base()
    if not base:
        return {"ok": False, "error": "MIYORI_TTS_BASE is not configured"}
    clean = (text or "").strip()
    if not clean:
        return {"ok": False, "error": "text is required"}

    endpoint = base if base.endswith("/audio/speech") else (
        f"{base}/audio/speech" if base.endswith("/v1") else f"{base}/v1/audio/speech"
    )
    model = (os.environ.get("MIYORI_TTS_MODEL") or "qwen3-tts").strip()
    eff_voice = (voice or os.environ.get("MIYORI_TTS_VOICE") or "alloy").strip()
    fmt = (response_format or "mp3").strip().lower()
    if fmt not in {"mp3", "wav", "opus", "aac", "flac", "pcm"}:
        fmt = "mp3"
    key = (os.environ.get("MIYORI_TTS_KEY") or "").strip()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if isinstance(speed, bool):
        return {"ok": False, "error": "invalid speed"}
    try:
        eff_speed = float(speed if speed is not None else 1.0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "invalid speed"}
    if not math.isfinite(eff_speed):
        return {"ok": False, "error": "invalid speed"}
    payload = {
        "model": model,
        "input": clean[:4000],
        "voice": eff_voice,
        "response_format": fmt,
        "speed": max(0.25, min(4.0, eff_speed)),
    }
    mime_map = {
        "mp3": "audio/mpeg",
        "wav": "audio/wav",
        "opus": "audio/ogg",
        "aac": "audio/aac",
        "flac": "audio/flac",
        "pcm": "audio/pcm",
    }

    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=_timeout(), trust_env=not _is_local_url(endpoint)) as client:
            resp = client.post(endpoint, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        tts_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {"ok": False, "error": f"TTS service unavailable: {type(exc).__name__}: {exc}", "tts_ms": tts_ms}
    tts_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if resp.status_code >= 400:
        return {"ok": False, "error": f"TTS HTTP {resp.status_code}: {resp.text[:300]}", "tts_ms": tts_ms}
    return {
        "ok": True,
        "audio": bytes(resp.content),
        "media_type": mime_map.get(fmt, "audio/mpeg"),
        "tts_ms": tts_ms,
        "model": model,
        "voice": eff_voice,
    }
