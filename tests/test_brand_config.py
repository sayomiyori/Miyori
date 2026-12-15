"""Tests for server-env white-label branding and system prompt identity."""

from __future__ import annotations

from fastapi.testclient import TestClient

from agent import app as agent_app, core


def test_brand_info_defaults_and_env_override(monkeypatch) -> None:
    for key in (
        "MIYORI_BRAND_NAME",
        "MIYORI_AGENT_NAME",
        "MIYORI_AGENT_NAME_EN",
        "MIYORI_AGENT_NAME_DATIVE",
        "MIYORI_AGENT_GENDER",
        "MIYORI_BRAND_BADGE",
        "MIYORI_HERO_SUBTITLE_RU",
        "MIYORI_HERO_SUBTITLE_EN",
    ):
        monkeypatch.delenv(key, raising=False)

    d = core.brand_info()
    assert d["brand_name"] == "Miyori Studio"
    assert d["agent_name_ru"] == "Miyori"
    assert d["agent_name_en"] == "Miyori"
    assert d["agent_gender_ru"] == "f"

    monkeypatch.setenv("MIYORI_BRAND_NAME", "Acme Studio")
    monkeypatch.setenv("MIYORI_AGENT_NAME", "Master")
    monkeypatch.setenv("MIYORI_AGENT_NAME_EN", "Master")
    monkeypatch.setenv("MIYORI_AGENT_NAME_DATIVE", "Master")
    monkeypatch.setenv("MIYORI_AGENT_GENDER", "m")
    monkeypatch.setenv("MIYORI_BRAND_BADGE", "AC")

    client = TestClient(agent_app.app)
    resp = client.get("/api/brand")
    assert resp.status_code == 200
    data = resp.json()
    assert data["brand_name"] == "Acme Studio"
    assert data["agent_name_ru"] == "Master"
    assert data["agent_gender_ru"] == "m"
    assert data["logo_badge"] == "AC"

    sys_prompt = core._system_prompt()
    assert "Master" in sys_prompt
    assert "Acme Studio" in sys_prompt
