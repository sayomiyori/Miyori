"""Tests for Phase 6 declarative typed MCP Apps widgets (zero model-supplied JS)."""
from __future__ import annotations

import json

from agent import mcp as mcp_mod


def test_validate_all_five_declarative_widget_kinds() -> None:
    samples = [
        {
            "kind": "metrics",
            "title": "GPU Rig",
            "items": [
                {"label": "GPU 0", "value": "680.0 t/s", "delta": "+5.5%", "tone": "good"},
                {"label": "VRAM", "value": "20.5 GiB", "tone": "neutral"},
            ],
        },
        {
            "kind": "kv",
            "title": "Server Info",
            "items": [
                {"key": "Host", "value": "hardpro-llm"},
                {"key": "Context", "value": "524288"},
            ],
        },
        {
            "kind": "table",
            "title": "Models",
            "columns": ["Model", "Card", "Context"],
            "rows": [
                ["qwen4-35b-a3b", "GPU 0", "512K"],
                ["media_router", "GPU 2", "0"],
            ],
        },
        {
            "kind": "status",
            "title": "Healthcheck",
            "status": "ok",
            "summary": "All services active",
            "details": ["agent :9444 OK", "gateway :8775 OK"],
        },
        {
            "kind": "list",
            "title": "Artifacts",
            "items": [
                {"label": "report.pdf", "detail": "12 pages", "badge": "PDF"},
                "notes.md",
            ],
        },
    ]

    extracted = mcp_mod.extract_mcp_widgets({"miyori_widgets": samples})
    assert [w["kind"] for w in extracted] == ["metrics", "kv", "table", "status", "list"]
    assert extracted[0]["items"][0]["tone"] == "good"
    assert extracted[2]["rows"][1][0] == "media_router"
    assert extracted[3]["status"] == "ok"
    assert extracted[4]["items"][1]["label"] == "notes.md"


def test_widget_validator_rejects_script_html_and_unknown_kinds() -> None:
    bad_payloads = [
        {"kind": "html", "title": "XSS", "html": "<script>alert(1)</script>"},
        {"kind": "kv", "title": "XSS", "items": [{"key": "a", "value": "b"}], "onclick": "alert(1)"},
        {"kind": "kv", "title": "XSS", "items": [{"key": "a", "value": "javascript:alert(1)"}]},
        {"kind": "status", "title": "Bad", "status": "ok", "summary": "<script>evil()</script>"},
        {"kind": "iframe", "title": "Embed", "srcdoc": "<p>hi</p>"},
        {"kind": "unknown_widget", "title": "Nope", "items": [{"label": "x"}]},
    ]
    for payload in bad_payloads:
        assert mcp_mod.validate_mcp_widget(payload) is None

    mixed = mcp_mod.extract_mcp_widgets(
        json.dumps({
            "miyori_widgets": [
                bad_payloads[0],
                {"kind": "status", "title": "Safe", "status": "info", "summary": "Clean"},
            ]
        })
    )
    assert len(mixed) == 1
    assert mixed[0]["title"] == "Safe"


def test_mcp_call_extracts_widget_resource_safely(monkeypatch) -> None:
    mcp_mod.clear_call_logs()
    srv = mcp_mod.McpServer(name="docs", url="http://127.0.0.1:9101/mcp")

    def fake_req(method: str, params=None, timeout=None):
        return {
            "content": [
                {
                    "type": "resource",
                    "resource": {
                        "uri": "miyori://widget/summary",
                        "mimeType": mcp_mod.WIDGET_MIME_TYPE,
                        "text": json.dumps({
                            "miyori_widgets": [
                                {"kind": "status", "title": "Indexed", "status": "ok", "summary": "3 files"},
                                {"kind": "kv", "title": "Bad", "html": "<script>x</script>", "items": [{"key": "k", "value": "v"}]},
                            ]
                        }),
                    },
                }
            ],
            "isError": False,
        }

    monkeypatch.setattr(srv, "request", fake_req)
    res = srv.call("doc_stats", {})
    assert res["ok"] is True
    widgets = mcp_mod.extract_mcp_widgets(res["content"])
    assert len(widgets) == 1
    assert widgets[0]["kind"] == "status"
    assert widgets[0]["summary"] == "3 files"
