"""Root pytest configuration: isolate tests from live host MIYORI_* environment variables."""
from __future__ import annotations

import pytest

_ISOLATED_ENV_VARS: tuple[str, ...] = (
    "MIYORI_ENV_FILE",
    "MIYORI_MODELS_FILE",
    "MIYORI_MODEL_BASE",
    "MIYORI_EMBED_BASE",
    "MIYORI_QDRANT_URL",
    "MIYORI_QDRANT_API_KEY",
    "MIYORI_RETRIEVAL_URL",
    "MIYORI_RETRIEVAL_TOKEN",
    "MIYORI_RERANK_BASE",
    "MIYORI_MCP_TOKEN",
    "MIYORI_TA_AUTH_TOKEN",
    "MIYORI_TA_AGENT_TOKEN",
    "MIYORI_STUDIOFLOW_URL",
    "MIYORI_BG_URL",
    "MIYORI_MEDIA_ROUTER_URL",
    "MIYORI_COMFY_URL",
    "MIYORI_ASR_URL",
    "MIYORI_TTS_URL",
    "MIYORI_LANGFUSE_HOST",
    "MIYORI_LANGFUSE_PUBLIC_KEY",
    "MIYORI_LANGFUSE_SECRET_KEY",
    "MIYORI_WORKSPACE",
    "MIYORI_DB",
    "MIYORI_ADMIN_USER",
    "MIYORI_ADMIN_PASS",
    "MIYORI_COOKIE_SECRET",
)


@pytest.fixture(autouse=True)
def _isolate_live_miyori_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent production host miyori.env variables from leaking into unit tests."""
    for name in _ISOLATED_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
