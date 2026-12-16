"""Unit tests for Miyori 1C:Retail mTLS reader MCP tools (onec_status/search/offers/report/order)."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parents[1]
WH_SIMF = "11111111-1111-1111-1111-111111111111"
WH_SEVA = "22222222-2222-2222-2222-222222222222"
PROD_GLOVES = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
VAR_10OZ = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
PROD_HELMET = "cccccccc-cccc-cccc-cccc-cccccccccccc"
VAR_M = "dddddddd-dddd-dddd-dddd-dddddddddddd"


def _load_onec_srv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    certs_dir = tmp_path / "certs"
    certs_dir.mkdir(exist_ok=True)
    for fn in ("ca.pem", "client.pem", "client.key"):
        (certs_dir / fn).write_text("DUMMY", encoding="utf-8")

    cfg_path = tmp_path / "reader.json"
    cfg_path.write_text(
        json.dumps({
            "host": "127.0.0.1",
            "port": 18771,
            "server_name": "hardpro-onec-reader",
            "ssh_relay": True,
            # Host-style paths should cleanly remap to ONEC_CERTS_DIR/<basename>
            "ca": "/home/hp_local_llm/.config/hardpro-onec/ca.pem",
            "cert": "/home/hp_local_llm/.config/hardpro-onec/client.pem",
            "key": "/home/hp_local_llm/.config/hardpro-onec/client.key",
            "warehouses": {
                "Симферополь": WH_SIMF,
                "Севастополь": WH_SEVA,
            },
        }),
        encoding="utf-8",
    )

    snap_dir = tmp_path / "snapshots"
    snap_dir.mkdir(exist_ok=True)
    (snap_dir / "catalog-knowledge.json").write_text(
        json.dumps({
            "schema": 1,
            "catalog": {
                "момент": "16.12.2026 12:00 МСК",
                "склады": ["Севастополь", "Симферополь"],
                "товары": [
                    {
                        "код": "00-00000004",
                        "товар": "Боксерские перчатки Everlast Elite ProStyle",
                        "артикул": "evl-P00001197-10",
                        "product": PROD_GLOVES,
                        "id": VAR_10OZ,
                        "вариант": "10 oz Бело-черный",
                    },
                    {
                        "код": "00-00000099",
                        "товар": "Шлем боксерский Everlast",
                        "артикул": "evl-SH-M",
                        "product": PROD_HELMET,
                        "id": VAR_M,
                        "вариант": "M Черный",
                    },
                ],
            },
            "metadata_by_code": {
                "00-00000004": {
                    "code": "00-00000004",
                    "title": "Боксерские перчатки Everlast Elite ProStyle",
                    "full_name": "Боксерские перчатки Everlast Elite ProStyle тренировочные",
                    "manufacturer": "Everlast",
                    "kind": "Бокс и единоборства",
                    "description": "Тренировочные перчатки из синтетической кожи.",
                },
            },
            "offers_by_product": {
                PROD_GLOVES: {
                    "variants": {
                        VAR_10OZ: {
                            "price": "4990.00",
                            "free": {"Симферополь": 2, "Севастополь": 1},
                        }
                    }
                }
            },
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    mcp_dir = str(HERE / "config/mcp")
    if mcp_dir not in sys.path:
        sys.path.insert(0, mcp_dir)
    stub_dir = tmp_path / "mcp_stub"
    fastmcp_dir = stub_dir / "mcp" / "server"
    fastmcp_dir.mkdir(parents=True, exist_ok=True)
    (stub_dir / "mcp" / "__init__.py").write_text("", encoding="utf-8")
    (stub_dir / "mcp" / "server" / "__init__.py").write_text("", encoding="utf-8")
    (fastmcp_dir / "fastmcp.py").write_text(
        "class FastMCP:\n"
        "    def __init__(self, *a, **kw): pass\n"
        "    def tool(self, *a, **kw): return lambda fn: fn\n"
        "    def run(self, *a, **kw): pass\n",
        encoding="utf-8",
    )
    if str(stub_dir) not in sys.path:
        sys.path.insert(0, str(stub_dir))

    monkeypatch.setenv("ONEC_READER_CONFIG", str(cfg_path))
    monkeypatch.setenv("ONEC_CERTS_DIR", str(certs_dir))
    monkeypatch.setenv("ONEC_SNAPSHOT_DIR", str(snap_dir))
    monkeypatch.setenv("MCP_HOST", "127.0.0.1")

    from miyori_mcp import onec_srv
    importlib.reload(onec_srv)
    # Bypass actual SSLContext loading since dummy PEMs are not valid X.509 certs.
    monkeypatch.setattr(onec_srv.ssl, "create_default_context", lambda cafile=None: type("_Ctx", (), {
        "verify_mode": None,
        "load_cert_chain": lambda self, c, k: None,
    })())
    return onec_srv


def test_onec_search_offers_report_order_and_strict_no_silent_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    srv = _load_onec_srv(monkeypatch, tmp_path)

    # Mock live mTLS HTTP responses from hardpro-onec-reader
    def fake_get_json(route: str, params=None, timeout: float = 20.0):
        if route == "/v1/catalog":
            return {
                "items": [
                    {
                        "код": "00-00000004",
                        "товар": "Боксерские перчатки Everlast Elite ProStyle",
                        "артикул": "evl-P00001197-10",
                        "product": PROD_GLOVES,
                        "id": VAR_10OZ,
                        "вариант": "10 oz Бело-черный",
                    },
                    {
                        "код": "00-00000099",
                        "товар": "Шлем боксерский Everlast",
                        "артикул": "evl-SH-M",
                        "product": PROD_HELMET,
                        "id": VAR_M,
                        "вариант": "M Черный",
                    },
                ],
                "next": None,
            }
        if route == "/v1/offers":
            return {
                "as_of": "2026-12-16T11:30:00+00:00",
                "balances": [
                    {
                        "product": PROD_GLOVES,
                        "variant": VAR_10OZ,
                        "warehouse": WH_SIMF,
                        "on_hand": 5,
                        "reserved": 2,
                    },
                    {
                        "product": PROD_GLOVES,
                        "variant": VAR_10OZ,
                        "warehouse": WH_SEVA,
                        "on_hand": 1,
                        "reserved": 1,
                    },
                ],
                "prices": [
                    {
                        "product": PROD_GLOVES,
                        "variant": VAR_10OZ,
                        "price": "5490.00",
                        "currency": "RUB",
                    }
                ],
            }
        if route == "/v1/report":
            return {
                "kind": params["kind"],
                "start": params["start"],
                "end": params["end"],
                "quantity": "142",
                "amount": "684250.50",
            }
        if route == "/v1/order":
            return {
                "result": "found",
                "number": params["number"],
                "site_number": "HP-9012",
                "order_date": "2026-12-16T10:15:00",
                "status": "К выполнению",
                "cancelled": "0",
                "amount": "5490.00",
                "payment": "Оплачен",
                "delivery": "Самовывоз",
                "items": [{"title": "Боксерские перчатки Everlast", "variant": "10 oz", "quantity": "1", "cancelled": "0"}],
                "truncated": False,
            }
        raise AssertionError(f"unexpected route {route}")

    monkeypatch.setattr(srv.READER, "get_json", fake_get_json)

    # 1. Status
    st = json.loads(srv.onec_status(refresh_catalog=False))
    assert st["ok"] is True
    assert st["live_1c_connected"] is True
    assert set(st["warehouses"]) == {"Севастополь", "Симферополь"}
    assert st["catalog_variants"] == 2

    # 2. Stemmed Russian search ("боксерские шлемы" -> "Шлем боксерский Everlast")
    res_helmet = json.loads(srv.onec_search(query="боксерские шлемы", include_offers=False))
    assert res_helmet["ok"] is True
    assert res_helmet["count"] == 1
    assert res_helmet["products"][0]["code"] == "00-00000099"

    # 3. Live search with store + in_stock_only filter
    res_gloves = json.loads(srv.onec_search(query="Everlast Elite", store="Симферополь", in_stock_only=True))
    assert res_gloves["ok"] is True
    assert res_gloves["source"] == "live_1c"
    assert res_gloves["count"] == 1
    var = res_gloves["products"][0]["variants"][0]
    assert var["price_rub"] == 5490
    assert var["warehouses"]["Симферополь"] == {"on_hand": 5, "reserved": 2, "free": 3}

    # 4. Direct onec_offers by 1C code
    off = json.loads(srv.onec_offers(products="00-00000004"))
    assert off["ok"] is True
    assert off["source"] == "live_1c"
    assert off["items"][0]["warehouses"]["Севастополь"]["free"] == 0

    # 5. Turnover report & order lookup
    rep = json.loads(srv.onec_report(kind="sales", start="2026-12-01", end="2026-12-16"))
    assert rep["ok"] is True
    assert rep["quantity"] == 142
    assert rep["amount_rub"] == 684250.5

    ord_res = json.loads(srv.onec_order(number="HP-9012", year="2026"))
    assert ord_res["ok"] is True
    assert ord_res["result"] == "found"
    assert ord_res["amount_rub"] == 5490

    # 6. Strict no-silent-fallback when live 1C link drops
    def fail_live(route: str, params=None, timeout: float = 20.0):
        raise RuntimeError("1C reader connection failed: ConnectionRefusedError")

    monkeypatch.setattr(srv.READER, "get_json", fail_live)
    err = json.loads(srv.onec_offers(products="00-00000004", allow_snapshot=False))
    assert err["ok"] is False
    assert "live 1C offers unavailable" in err["error"]
    assert err["snapshot_available"] is True
    assert err["snapshot_moment"] == "16.12.2026 12:00 МСК"

    snap_fb = json.loads(srv.onec_offers(products="00-00000004", allow_snapshot=True))
    assert snap_fb["ok"] is True
    assert snap_fb["source"] == "offline_snapshot"
    assert snap_fb["items"][0]["warehouses"]["Симферополь"]["free"] == 2

    # 7. mTLS reader://odata routing + warehouse name hydration
    monkeypatch.setattr(srv, "BASE", "reader://odata")
    monkeypatch.setattr(srv, "ALLOWED", set())

    def fake_request_raw(route: str, params=None, timeout: float = 20.0):
        if route == "/odata/$metadata":
            return 200, '<Edmx><EntitySet Name="Catalog_Склады"/><EntitySet Name="Catalog_Номенклатура"/></Edmx>'
        if route == "/odata/Catalog_Склады":
            return 200, json.dumps({"value": [{"Ref_Key": WH_SIMF, "Description": "<Объект не найден> (1:2)", "DeletionMark": False}]})
        if route == "/odata/Catalog_Номенклатура('00-00000004')":
            return 200, json.dumps({"Code": "00-00000004", "Description": "Боксерские перчатки"})
        raise AssertionError(f"unexpected raw route {route}")

    monkeypatch.setattr(srv.READER, "request_raw", fake_request_raw)
    m_ents = json.loads(srv.onec_entities())
    assert m_ents["ok"] is True and m_ents["transport"] == "mtls_reader"
    assert "Catalog_Склады" in m_ents["entities"]
    m_wh = json.loads(srv.onec_query("Catalog_Склады"))
    assert m_wh["ok"] is True and m_wh["data"][0]["Description"] == "Симферополь"
    m_item = json.loads(srv.onec_get("Catalog_Номенклатура", "00-00000004"))
    assert m_item["Code"] == "00-00000004"


def test_onec_odata_tools_http_roundtrip_and_write_gate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from urllib.parse import unquote

    class _ODataHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = unquote(self.path.split("?", 1)[0])
            if path == "/$metadata":
                body = (
                    b'<?xml version="1.0" encoding="utf-8"?>'
                    b'<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">'
                    b'<Schema Namespace="StandardODATA"><EntityContainer Name="DefaultContainer">'
                    b'<EntitySet Name="Catalog_\xd0\x9d\xd0\xbe\xd0\xbc\xd0\xb5\xd0\xbd\xd0\xba\xd0\xbb\xd0\xb0\xd1\x82\xd1\x83\xd1\x80\xd0\xb0" EntityType="StandardODATA.Catalog"/>'
                    b"</EntityContainer></Schema></edmx:Edmx>"
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/Catalog_Номенклатура":
                body = json.dumps({"value": [{"Code": "00-00000004", "Description": "Gloves"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/Catalog_Номенклатура('00-00000004')":
                body = json.dumps({"Code": "00-00000004", "Description": "Gloves"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _ODataHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        monkeypatch.setenv("ONEC_BASE", f"http://127.0.0.1:{port}")
        monkeypatch.setenv("ONEC_ENTITIES", "Catalog_Номенклатура")
        monkeypatch.setenv("ONEC_ALLOW_WRITE", "0")
        srv = _load_onec_srv(monkeypatch, tmp_path)

        ents = json.loads(srv.onec_entities())
        assert ents["ok"] is True
        assert ents["entities"] == ["Catalog_Номенклатура"]

        q = json.loads(srv.onec_query("Catalog_Номенклатура", top=5))
        assert q["ok"] is True
        assert q["rows"] == 1
        assert q["data"][0]["Code"] == "00-00000004"

        g = json.loads(srv.onec_get("Catalog_Номенклатура", "00-00000004"))
        assert g["Description"] == "Gloves"

        cr = json.loads(srv.onec_create("Catalog_Номенклатура", '{"Description":"X"}'))
        up = json.loads(srv.onec_update("Catalog_Номенклатура", "00-00000004", '{"Description":"Y"}'))
        assert cr["ok"] is False and "ONEC_ALLOW_WRITE=0" in cr["error"]
        assert up["ok"] is False and "ONEC_ALLOW_WRITE=0" in up["error"]
    finally:
        server.shutdown()
        server.server_close()
