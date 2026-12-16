"""Tests for PDF inline preview headers, workspace inline media serving, and anti-refusal prompt."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import core as agent_core


def test_preview_response_pdf_inline() -> None:
    resp = agent_app._preview_response(b"%PDF-1.4\n%test\n", "docs/manual.pdf")
    assert resp.media_type == "application/pdf"
    assert resp.headers.get("content-disposition") == "inline"
    assert resp.headers.get("x-content-type-options") == "nosniff"


def test_api_ws_file_inline_pdf_and_image(tmp_path: Path, monkeypatch) -> None:
    pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\n"
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    (tmp_path / "report.pdf").write_bytes(pdf_bytes)
    (tmp_path / "chart.png").write_bytes(png_bytes)

    monkeypatch.setattr(agent_app, "_user_default_workspace", lambda _user: tmp_path)
    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "qa_user"
    try:
        client = TestClient(agent_app.app)

        r_pdf = client.get("/api/workspace/file", params={"path": "report.pdf", "inline": 1})
        assert r_pdf.status_code == 200
        assert r_pdf.content == pdf_bytes
        assert r_pdf.headers.get("content-type", "").startswith("application/pdf")
        assert r_pdf.headers.get("content-disposition") == "inline"

        r_img = client.get("/api/workspace/file", params={"path": "chart.png", "inline": 1})
        assert r_img.status_code == 200
        assert r_img.content == png_bytes
        assert r_img.headers.get("content-type", "").startswith("image/png")
        assert r_img.headers.get("content-disposition") == "inline"
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)


def test_system_prompt_has_inline_media_anti_refusal_directive() -> None:
    prompt = agent_core._system_prompt()
    assert "Inline Media & File Rendering" in prompt
    assert "NEVER claim that you 'cannot show images'" in prompt
    assert "EXACT file path" in prompt
