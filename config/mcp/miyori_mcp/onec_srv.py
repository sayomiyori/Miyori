"""1C server: live production 1C:Retail via mTLS reader (:18771) + optional OData.

Read is the default and the only mode that works out of the box.
- Production 1C:Retail (`hardpro-onec-reader` over SSH/mTLS loopback :18771) provides
  `onec_status`, `onec_search`, `onec_offers`, `onec_report`, and `onec_order`.
- Optional OData (`ONEC_BASE` + `ONEC_ENTITIES`) keeps `onec_entities`, `onec_query`,
  `onec_get`, `onec_create`, and `onec_update` (writes gated by `ONEC_ALLOW_WRITE=1`).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import socket
import ssl
import threading
import time
from typing import Any
from urllib.parse import quote, urlencode
from uuid import UUID

import httpx
from mcp.server.fastmcp import FastMCP

from .common import clip, env, env_flag, env_int, fail, mcp_transport_security, ok, run_mcp_http

mcp = FastMCP(
    "miyori-onec",
    host=env("MCP_HOST", "127.0.0.1"),
    port=env_int("ONEC_PORT", 9103),
    stateless_http=True,
    transport_security=mcp_transport_security(),
)

BASE = env("ONEC_BASE").rstrip("/")
USER = env("ONEC_USER")
PASSWORD = env("ONEC_PASSWORD")
TIMEOUT = env_int("ONEC_TIMEOUT", 60)
ALLOW_WRITE = env_flag("ONEC_ALLOW_WRITE", False)
MAX_ROWS = env_int("ONEC_MAX_ROWS", 500)
ALLOWED = {name.strip() for name in env("ONEC_ENTITIES").split(",") if name.strip()}

MSK = timezone(timedelta(hours=3))
_TRANSIENT_ERRORS = (ConnectionResetError, BrokenPipeError, ssl.SSLEOFError, EOFError)
_MAX_READER_BYTES = 2 * 1024 * 1024


def _norm_text(raw: str) -> str:
    return (raw or "").casefold().replace("ё", "е")


def _tokenize_query(raw: str) -> list[str]:
    return [tok for tok in re.findall(r"[a-zа-я0-9._-]+", _norm_text(raw)) if tok]


def _decimal_or_none(val: Any) -> Decimal | None:
    if val is None or val == "":
        return None
    try:
        dec = Decimal(str(val).replace(",", ".").strip())
    except InvalidOperation:
        return None
    return dec if dec.is_finite() else None


def _fmt_num(val: Decimal | None) -> float | None:
    if val is None:
        return None
    return float(val.quantize(Decimal("0.01"))) if val != val.to_integral_value() else int(val)


def _fmt_msk(iso_raw: str) -> str:
    raw = (iso_raw or "").strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(MSK).strftime("%Y-%m-%d %H:%M:%S МСК")
    except ValueError:
        return raw


class OnecReaderBridge:
    """Thread-safe mTLS client & catalog cache for hardpro-onec-reader (:18771)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cfg: dict[str, Any] | None = None
        self._cfg_path: str = ""
        self._cfg_mtime: float = -1.0
        self._ssl_ctx: ssl.SSLContext | None = None
        self._stores: dict[str, str] = {}
        self._store_names: dict[str, str] = {}

        self._rows: list[dict[str, str]] = []
        self._by_code: dict[str, list[int]] = {}
        self._by_product: dict[str, list[int]] = {}
        self._by_article: dict[str, list[int]] = {}
        self._metadata_by_code: dict[str, dict[str, str]] = {}
        self._snapshot_offers: dict[str, dict[str, Any]] = {}
        self._snapshot_moment: str = ""
        self._catalog_source: str = "unloaded"
        self._catalog_updated_at: float = 0.0
        self._refresh_in_flight: bool = False
        self._last_refresh_error: str = ""

    def _config_path(self) -> Path | None:
        raw = (os.environ.get("ONEC_READER_CONFIG") or "").strip()
        if raw:
            cand = Path(raw)
            if cand.is_file():
                return cand
        default_mount = Path("/onec-link/reader.json")
        if default_mount.is_file():
            return default_mount
        return None

    def _certs_dir(self) -> Path:
        raw = (os.environ.get("ONEC_CERTS_DIR") or "").strip()
        return Path(raw) if raw else Path("/onec-certs")

    def _snapshot_dir(self) -> Path:
        raw = (os.environ.get("ONEC_SNAPSHOT_DIR") or "").strip()
        return Path(raw) if raw else Path("/onec-snapshots")

    def _catalog_ttl(self) -> int:
        return max(30, env_int("ONEC_CATALOG_TTL", 600))

    def _resolve_cert_path(self, raw_path: str) -> Path:
        p = Path(str(raw_path or "").strip())
        if p.is_file():
            return p
        mapped = self._certs_dir() / p.name
        if mapped.is_file():
            return mapped
        raise RuntimeError(f"1C mTLS credential file missing: {p.name}")

    def _load_config(self) -> dict[str, Any]:
        cfg_path = self._config_path()
        if cfg_path is None:
            raise RuntimeError("1C reader config (ONEC_READER_CONFIG / /onec-link/reader.json) is not mounted")
        mtime = cfg_path.stat().st_mtime
        with self._lock:
            if self._cfg is not None and self._cfg_path == str(cfg_path) and self._cfg_mtime == mtime:
                return self._cfg
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            ca = self._resolve_cert_path(data["ca"])
            cert = self._resolve_cert_path(data["cert"])
            key = self._resolve_cert_path(data["key"])
            ctx = ssl.create_default_context(cafile=str(ca))
            ctx.verify_mode = ssl.CERT_REQUIRED
            ctx.load_cert_chain(str(cert), str(key))
            stores = {str(name): str(UUID(str(uid))) for name, uid in (data.get("warehouses") or {}).items()}
            self._cfg = data
            self._cfg_path = str(cfg_path)
            self._cfg_mtime = mtime
            self._ssl_ctx = ctx
            self._stores = stores
            self._store_names = {uid: name for name, uid in stores.items()}
            return data

    def is_configured(self) -> bool:
        return self._config_path() is not None

    def stores_map(self) -> dict[str, str]:
        with self._lock:
            stores = dict(self._stores)
        if not stores and self.is_configured():
            self._load_config()
            with self._lock:
                stores = dict(self._stores)
        return stores

    @staticmethod
    def _decode_chunked_http_body(body: bytes, max_bytes: int = _MAX_READER_BYTES) -> bytes:
        out = bytearray()
        pos = 0
        n = len(body)
        saw_eof = False
        while pos < n:
            crlf = body.find(b"\r\n", pos)
            if crlf < 0:
                raise RuntimeError("1C reader returned malformed chunked response")
            size_tok = body[pos:crlf].split(b";", 1)[0].strip()
            try:
                chunk_size = int(size_tok, 16)
            except ValueError as exc:
                raise RuntimeError("1C reader returned invalid chunk size") from exc
            if chunk_size < 0:
                raise RuntimeError("1C reader returned negative chunk size")
            pos = crlf + 2
            if chunk_size == 0:
                saw_eof = True
                break
            if pos + chunk_size > n:
                raise RuntimeError("1C reader returned truncated chunked body")
            if len(out) + chunk_size > max_bytes:
                raise RuntimeError("1C reader response exceeded 2 MiB limit")
            out.extend(body[pos : pos + chunk_size])
            pos += chunk_size
            if body[pos : pos + 2] != b"\r\n":
                raise RuntimeError("1C reader returned malformed chunk terminator")
            pos += 2
        if not saw_eof:
            raise RuntimeError("1C reader returned truncated chunked response")
        return bytes(out)

    def _request_raw_once(self, route: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> tuple[int, str]:
        cfg = self._load_config()
        with self._lock:
            ssl_ctx = self._ssl_ctx
        assert ssl_ctx is not None
        connect_host = "127.0.0.1" if cfg.get("ssh_relay") else str(cfg["host"])
        port = int(cfg["port"])
        server_name = str(cfg.get("server_name") or cfg["host"])
        safe_route = quote(route, safe="/()'-_.$%")
        qs = ("?" + urlencode(params)) if params else ""
        req = (
            f"GET {safe_route}{qs} HTTP/1.1\r\n"
            f"Host: {server_name}\r\n"
            "Accept: application/json, application/xml;q=0.9\r\n"
            "Connection: close\r\n\r\n"
        ).encode("utf-8")
        try:
            with socket.create_connection((connect_host, port), timeout=timeout) as sock:
                with ssl_ctx.wrap_socket(sock, server_hostname=server_name) as tls:
                    tls.settimeout(timeout)
                    tls.sendall(req)
                    chunks: list[bytes] = []
                    total = 0
                    while True:
                        buf = tls.recv(65536)
                        if not buf:
                            break
                        total += len(buf)
                        if total > _MAX_READER_BYTES:
                            raise RuntimeError("1C reader response exceeded 2 MiB limit")
                        chunks.append(buf)
        except OSError as exc:
            raise RuntimeError(f"1C reader connection failed: {type(exc).__name__}") from exc

        raw = b"".join(chunks)
        head, sep, body = raw.partition(b"\r\n\r\n")
        if not sep:
            raise RuntimeError("1C reader returned an incomplete HTTP response")
        head_lines = head.splitlines()
        first_line = head_lines[0].decode("utf-8", "replace")
        parts = first_line.split(" ", 2)
        status = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
        is_chunked = False
        for hline in head_lines[1:]:
            k, _, v = hline.partition(b":")
            if k.strip().lower() == b"transfer-encoding" and b"chunked" in v.lower():
                is_chunked = True
                break
        if is_chunked:
            body = self._decode_chunked_http_body(body, max_bytes=_MAX_READER_BYTES)
        return status, body.decode("utf-8", "replace")

    def request_raw(self, route: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> tuple[int, str]:
        try:
            st, text = self._request_raw_once(route, params, timeout=timeout)
            if st == 503:
                time.sleep(0.4)
                st, text = self._request_raw_once(route, params, timeout=timeout)
            return st, text
        except RuntimeError as exc:
            if any(name in str(exc) for name in ("ConnectionResetError", "BrokenPipeError", "SSLEOFError", "EOFError")):
                time.sleep(0.4)
                return self._request_raw_once(route, params, timeout=timeout)
            raise

    def _request_once(self, route: str, params: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
        status, text = self._request_raw_once(route, params, timeout=timeout)
        if status != 200:
            raise RuntimeError(f"1C reader HTTP {status} on {route}")
        try:
            return json.loads(text)
        except ValueError as exc:
            raise RuntimeError(f"1C reader returned invalid JSON on {route}") from exc

    def get_json(self, route: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
        q = params or {}
        try:
            return self._request_once(route, q, timeout=timeout)
        except RuntimeError as exc:
            # Retry once on transient SSH tunnel / reader reset.
            if any(name in str(exc) for name in ("ConnectionResetError", "BrokenPipeError", "SSLEOFError", "EOFError", "HTTP 503")):
                time.sleep(0.4)
                return self._request_once(route, q, timeout=timeout)
            raise

    def _index_rows(
        self,
        rows: list[dict[str, str]],
        *,
        source: str,
        moment: str = "",
        metadata: dict[str, dict[str, str]] | None = None,
        snapshot_offers: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        by_code: dict[str, list[int]] = {}
        by_product: dict[str, list[int]] = {}
        by_article: dict[str, list[int]] = {}
        clean_rows: list[dict[str, str]] = []
        for idx, row in enumerate(rows):
            code = str(row.get("код") or "").strip()
            title = str(row.get("товар") or "").strip()
            art = str(row.get("артикул") or "").strip()
            prod = str(row.get("product") or "").strip().lower()
            vid = str(row.get("id") or "").strip().lower()
            var = str(row.get("вариант") or "").strip()
            clean = {
                "код": code,
                "товар": title,
                "артикул": art,
                "product": prod,
                "id": vid,
                "вариант": var,
                "_hay": _norm_text(f"{code} {art} {title} {var}"),
            }
            clean_rows.append(clean)
            if code:
                by_code.setdefault(code.casefold(), []).append(idx)
            if prod:
                by_product.setdefault(prod, []).append(idx)
            if art:
                by_article.setdefault(art.casefold(), []).append(idx)

        with self._lock:
            self._rows = clean_rows
            self._by_code = by_code
            self._by_product = by_product
            self._by_article = by_article
            if metadata is not None:
                self._metadata_by_code = metadata
            if snapshot_offers is not None:
                self._snapshot_offers = snapshot_offers
            if moment:
                self._snapshot_moment = moment
            self._catalog_source = source
            self._catalog_updated_at = time.monotonic()

    def _load_snapshot_if_needed(self) -> None:
        with self._lock:
            if self._rows:
                return
        sdir = self._snapshot_dir()
        ck = sdir / "catalog-knowledge.json"
        ls = sdir / "live-snapshot.json"
        if ck.is_file():
            try:
                data = json.loads(ck.read_text(encoding="utf-8"))
                cat = data.get("catalog") or {}
                rows = cat.get("товары") or []
                if rows:
                    self._index_rows(
                        rows,
                        source="snapshot",
                        moment=str(cat.get("момент") or ""),
                        metadata=data.get("metadata_by_code") or {},
                        snapshot_offers=data.get("offers_by_product") or {},
                    )
                    return
            except (OSError, ValueError):
                pass
        if ls.is_file():
            try:
                cat = json.loads(ls.read_text(encoding="utf-8"))
                rows = cat.get("товары") or []
                if rows:
                    self._index_rows(
                        rows,
                        source="snapshot",
                        moment=str(cat.get("момент") or ""),
                    )
            except (OSError, ValueError):
                pass

    def _refresh_live_catalog_worker(self) -> None:
        try:
            after = ""
            rows: list[dict[str, str]] = []
            seen: set[tuple[str, str]] = set()
            for _ in range(2048):
                page = self.get_json("/v1/catalog", {"after": after}, timeout=20.0)
                for row in page.get("items") or []:
                    key = (str(row.get("product") or "").lower(), str(row.get("id") or "").lower())
                    if key in seen or not row.get("код") or not row.get("товар"):
                        continue
                    seen.add(key)
                    rows.append(row)
                cursor = page.get("next")
                if cursor is None:
                    break
                if not cursor or cursor == after:
                    break
                after = str(cursor)
            if rows:
                self._index_rows(rows, source="live_1c")
            with self._lock:
                self._last_refresh_error = ""
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._last_refresh_error = str(exc)
        finally:
            with self._lock:
                self._refresh_in_flight = False

    def ensure_catalog(self, *, trigger_bg_refresh: bool = True) -> None:
        self._load_snapshot_if_needed()
        if not trigger_bg_refresh or not self.is_configured():
            return
        now = time.monotonic()
        with self._lock:
            stale = (
                self._catalog_source != "live_1c"
                or (now - self._catalog_updated_at) >= self._catalog_ttl()
            )
            if stale and not self._refresh_in_flight:
                self._refresh_in_flight = True
                t = threading.Thread(target=self._refresh_live_catalog_worker, daemon=True)
                t.start()

    def catalog_stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "catalog_variants": len(self._rows),
                "catalog_products": len(self._by_product),
                "catalog_source": self._catalog_source,
                "snapshot_moment": self._snapshot_moment,
                "refresh_in_flight": self._refresh_in_flight,
                "last_refresh_error": self._last_refresh_error,
            }

    def resolve_product_tokens(self, tokens_csv: str) -> tuple[list[str], list[str]]:
        """Resolve codes, articles, or product UUIDs into (list_of_product_uuids, unresolved_tokens)."""
        self.ensure_catalog(trigger_bg_refresh=True)
        with self._lock:
            rows = self._rows
            by_product = self._by_product
            by_code = self._by_code
            by_article = self._by_article
        configured = self.is_configured()
        resolved: list[str] = []
        unresolved: list[str] = []
        seen: set[str] = set()
        for raw in (tokens_csv or "").split(","):
            tok = raw.strip()
            if not tok:
                continue
            low = tok.casefold()
            matched_prod: str | None = None
            try:
                uid = str(UUID(tok)).lower()
                if uid in by_product or configured:
                    matched_prod = uid
            except ValueError:
                pass
            if matched_prod is None and low in by_code:
                matched_prod = rows[by_code[low][0]]["product"]
            if matched_prod is None and low in by_article:
                matched_prod = rows[by_article[low][0]]["product"]
            if matched_prod:
                if matched_prod not in seen:
                    seen.add(matched_prod)
                    resolved.append(matched_prod)
            else:
                unresolved.append(tok)
        return resolved, unresolved

    def search_products(
        self,
        *,
        query: str = "",
        code: str = "",
        article: str = "",
        limit_products: int = 24,
    ) -> list[dict[str, Any]]:
        self.ensure_catalog(trigger_bg_refresh=True)
        code_q = _norm_text(code.strip())
        art_q = _norm_text(article.strip())
        tokens = _tokenize_query(query)
        if not code_q and not art_q and not tokens:
            raise ValueError("provide query, code, or article")

        with self._lock:
            rows = self._rows
            meta_map = self._metadata_by_code

        prod_scores: dict[str, tuple[int, list[dict[str, str]]]] = {}
        for row in rows:
            if code_q and code_q not in row["код"].casefold():
                continue
            if art_q and art_q not in row["артикул"].casefold():
                continue
            score = 5 if code_q or art_q else 0
            if tokens:
                meta = meta_map.get(row["код"]) or {}
                hay = row["_hay"]
                if meta:
                    hay = f"{hay} {_norm_text(meta.get('manufacturer', ''))} {_norm_text(meta.get('kind', ''))}"
                matched_all = True
                for tok in tokens:
                    if tok in hay:
                        score += 3
                    elif len(tok) >= 5 and tok[:-2] in hay:
                        score += 1
                    else:
                        matched_all = False
                        break
                if not matched_all:
                    continue
            prod = row["product"]
            entry = prod_scores.get(prod)
            if entry is None:
                prod_scores[prod] = (score, [row])
            else:
                if score > entry[0]:
                    prod_scores[prod] = (score, entry[1] + [row])
                else:
                    entry[1].append(row)

        ranked = sorted(
            prod_scores.items(),
            key=lambda kv: (-kv[1][0], kv[1][1][0]["товар"], kv[1][1][0]["код"]),
        )[:limit_products]

        out: list[dict[str, Any]] = []
        for prod, (_, vrows) in ranked:
            head = vrows[0]
            meta = meta_map.get(head["код"]) or {}
            out.append({
                "product": prod,
                "code": head["код"],
                "title": head["товар"],
                "manufacturer": meta.get("manufacturer", ""),
                "kind": meta.get("kind", ""),
                "full_name": meta.get("full_name", ""),
                "description": clip(meta.get("description", ""), 400) if meta.get("description") else "",
                "variants": [
                    {
                        "variant_id": r["id"],
                        "variant": r["вариант"],
                        "article": r["артикул"],
                    }
                    for r in vrows
                ],
            })
        return out

    def format_offers_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        store_names = {uid: name for name, uid in self.stores_map().items()}
        stocks: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        for row in payload.get("balances") or []:
            key = (str(UUID(str(row["product"]))).lower(), str(UUID(str(row["variant"]))).lower())
            wh_uid = str(UUID(str(row["warehouse"]))).lower()
            wh_name = store_names.get(wh_uid, wh_uid)
            on_hand = _decimal_or_none(row.get("on_hand")) or Decimal(0)
            reserved = _decimal_or_none(row.get("reserved")) or Decimal(0)
            free = on_hand - reserved
            stocks.setdefault(key, {})[wh_name] = {
                "on_hand": _fmt_num(on_hand),
                "reserved": _fmt_num(reserved),
                "free": _fmt_num(free),
            }
        prices: dict[tuple[str, str], dict[str, Any]] = {}
        for row in payload.get("prices") or []:
            key = (str(UUID(str(row["product"]))).lower(), str(UUID(str(row["variant"]))).lower())
            p = _decimal_or_none(row.get("price"))
            prices[key] = {
                "price_rub": _fmt_num(p) if p is not None and p > 0 else None,
                "currency": str(row.get("currency") or "RUB").strip() or "RUB",
            }
        return {
            "as_of": str(payload.get("as_of") or ""),
            "as_of_msk": _fmt_msk(str(payload.get("as_of") or "")),
            "stocks": stocks,
            "prices": prices,
        }

    def fetch_live_offers(self, product_uuids: list[str]) -> dict[str, Any]:
        if not product_uuids:
            return {"as_of": "", "as_of_msk": "", "stocks": {}, "prices": {}}
        if len(product_uuids) > 24:
            product_uuids = product_uuids[:24]
        payload = self.get_json("/v1/offers", {"products": ",".join(product_uuids)}, timeout=20.0)
        return self.format_offers_payload(payload)

    def fetch_snapshot_offers(self, product_uuids: list[str]) -> dict[str, Any]:
        with self._lock:
            snap = self._snapshot_offers
            moment = self._snapshot_moment
        stocks: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        prices: dict[tuple[str, str], dict[str, Any]] = {}
        for prod in product_uuids:
            entry = snap.get(prod) or {}
            for vid, vdata in (entry.get("variants") or {}).items():
                key = (prod.lower(), str(vid).lower())
                free_map = vdata.get("free") or {}
                stocks[key] = {
                    st_name: {"on_hand": None, "reserved": None, "free": qty}
                    for st_name, qty in free_map.items()
                }
                if vdata.get("price") is not None:
                    prices[key] = {"price_rub": _fmt_num(_decimal_or_none(vdata.get("price"))), "currency": "RUB"}
        return {"as_of": moment, "as_of_msk": moment, "stocks": stocks, "prices": prices}


READER = OnecReaderBridge()


@mcp.tool()
def onec_status(refresh_catalog: bool = False) -> str:
    """Check live 1C:Retail mTLS connection (:18771), warehouse mapping, catalog size, and OData status."""
    configured = READER.is_configured()
    if refresh_catalog and configured:
        READER.ensure_catalog(trigger_bg_refresh=True)
    else:
        READER.ensure_catalog(trigger_bg_refresh=False)

    live_ok = False
    live_err = ""
    sample_items = 0
    if configured:
        try:
            page = READER.get_json("/v1/catalog", {"after": ""}, timeout=10.0)
            items = page.get("items") or []
            live_ok = isinstance(items, list) and len(items) > 0
            sample_items = len(items)
        except Exception as exc:  # noqa: BLE001
            live_err = str(exc)

    stats = READER.catalog_stats()
    return ok(
        live_1c_connected=live_ok,
        live_1c_error=live_err or None,
        database="1С:Розница (Hoster / base)" if configured else None,
        warehouses=sorted(READER.stores_map().keys()) if configured else [],
        sample_page_items=sample_items,
        odata_configured=bool(BASE),
        **stats,
    )


@mcp.tool()
def onec_search(
    query: str = "",
    code: str = "",
    article: str = "",
    store: str = "",
    in_stock_only: bool = False,
    include_offers: bool = True,
    allow_snapshot: bool = False,
    limit: int = 10,
) -> str:
    """Search 1C:Retail products and attach live warehouse stock and retail prices.

    Args:
        query: Search text (product name, size, color, brand), e.g. "боксерские перчатки Everlast".
        code: Exact or partial 1C product code, e.g. "00-00000004".
        article: Exact or partial SKU article.
        store: Optional warehouse filter substring, e.g. "Симферополь" or "Севастополь".
        in_stock_only: If True, return only variants with free stock > 0 in matching stores.
        include_offers: Fetch live stock & retail prices from 1C (/v1/offers) for matched products.
        allow_snapshot: If True and live 1C is offline, fall back to offline snapshot explicitly tagged.
        limit: Maximum number of products to return (1..24).
    """
    try:
        lim = max(1, min(int(limit), 24))
        candidates = READER.search_products(
            query=query,
            code=code,
            article=article,
            limit_products=24,
        )
        if not candidates:
            stats = READER.catalog_stats()
            return ok(products=[], count=0, source=stats["catalog_source"], snapshot_moment=stats["snapshot_moment"])

        offers_info: dict[str, Any] = {"as_of": "", "as_of_msk": "", "stocks": {}, "prices": {}}
        source = READER.catalog_stats()["catalog_source"]
        if include_offers:
            pids = [c["product"] for c in candidates[:24]]
            try:
                offers_info = READER.fetch_live_offers(pids)
                source = "live_1c"
            except Exception as exc:  # noqa: BLE001
                if not allow_snapshot:
                    stats = READER.catalog_stats()
                    return fail(
                        f"live 1C offers unavailable: {exc}",
                        snapshot_available=bool(stats["catalog_variants"]),
                        snapshot_moment=stats["snapshot_moment"] or None,
                    )
                offers_info = READER.fetch_snapshot_offers(pids)
                source = "offline_snapshot"

        store_filter = _norm_text(store.strip())
        results: list[dict[str, Any]] = []
        for prod_item in candidates:
            pid = prod_item["product"]
            enriched_variants: list[dict[str, Any]] = []
            for var in prod_item["variants"]:
                key = (pid, var["variant_id"])
                wh_map = offers_info["stocks"].get(key, {})
                if store_filter:
                    wh_map = {k: v for k, v in wh_map.items() if store_filter in _norm_text(k)}
                if in_stock_only:
                    has_free = any((v.get("free") or 0) > 0 for v in wh_map.values())
                    if not has_free:
                        continue
                price_info = offers_info["prices"].get(key)
                enriched_variants.append({
                    **var,
                    "price_rub": price_info["price_rub"] if price_info else None,
                    "warehouses": wh_map,
                })
            if in_stock_only and not enriched_variants:
                continue
            results.append({
                **prod_item,
                "variants": enriched_variants[:40],
                "variants_total": len(enriched_variants),
            })
            if len(results) >= lim:
                break

        return clip(
            json.dumps(
                {
                    "ok": True,
                    "source": source,
                    "as_of_msk": offers_info["as_of_msk"],
                    "count": len(results),
                    "products": results,
                },
                ensure_ascii=False,
                default=str,
            )
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def onec_offers(products: str, variant: str = "", allow_snapshot: bool = False) -> str:
    """Fetch live 1C warehouse stock (on_hand, reserved, free) and retail prices for up to 24 products.

    Args:
        products: Comma-separated 1C product codes (e.g. "00-00000004"), SKU articles, or product UUIDs.
        variant: Optional single variant UUID (queries fast /v1/stock when one product + variant is given).
        allow_snapshot: If True and live 1C is offline, fall back to offline snapshot explicitly tagged.
    """
    try:
        pids, unresolved = READER.resolve_product_tokens(products)
        if not pids:
            return fail("no matching products found in 1C catalog", unresolved=unresolved)

        var_clean = (variant or "").strip()
        if len(pids) == 1 and var_clean:
            vid = str(UUID(var_clean)).lower()
            try:
                reply = READER.get_json("/v1/stock", {"product": pids[0], "variant": vid}, timeout=15.0)
                store_names = {uid: name for name, uid in READER.stores_map().items()}
                wh_map: dict[str, dict[str, Any]] = {}
                for b in reply.get("balances") or []:
                    wh_uid = str(UUID(str(b["warehouse"]))).lower()
                    wh_name = store_names.get(wh_uid, wh_uid)
                    oh = _decimal_or_none(b.get("on_hand")) or Decimal(0)
                    res = _decimal_or_none(b.get("reserved")) or Decimal(0)
                    wh_map[wh_name] = {"on_hand": _fmt_num(oh), "reserved": _fmt_num(res), "free": _fmt_num(oh - res)}
                return ok(
                    source="live_1c",
                    product=pids[0],
                    variant=vid,
                    as_of_msk=_fmt_msk(str(reply.get("as_of") or "")),
                    warehouses=wh_map,
                    unresolved=unresolved,
                )
            except Exception as exc:  # noqa: BLE001
                if not allow_snapshot:
                    stats = READER.catalog_stats()
                    return fail(
                        f"live 1C stock unavailable: {exc}",
                        snapshot_available=bool(stats["catalog_variants"]),
                        snapshot_moment=stats["snapshot_moment"] or None,
                    )

        try:
            offers_info = READER.fetch_live_offers(pids[:24])
            source = "live_1c"
        except Exception as exc:  # noqa: BLE001
            if not allow_snapshot:
                stats = READER.catalog_stats()
                return fail(
                    f"live 1C offers unavailable: {exc}",
                    snapshot_available=bool(stats["catalog_variants"]),
                    snapshot_moment=stats["snapshot_moment"] or None,
                )
            offers_info = READER.fetch_snapshot_offers(pids[:24])
            source = "offline_snapshot"

        with READER._lock:
            by_product, rows = READER._by_product, READER._rows

        out_items: list[dict[str, Any]] = []
        for pid in pids[:24]:
            indices = by_product.get(pid) or []
            if not indices:
                for (p, v), wh in offers_info["stocks"].items():
                    if p == pid:
                        pr = offers_info["prices"].get((p, v))
                        out_items.append({
                            "product": p,
                            "variant_id": v,
                            "price_rub": pr["price_rub"] if pr else None,
                            "warehouses": wh,
                        })
                continue
            for idx in indices:
                row = rows[idx]
                key = (pid, row["id"])
                pr = offers_info["prices"].get(key)
                out_items.append({
                    "code": row["код"],
                    "title": row["товар"],
                    "article": row["артикул"],
                    "product": pid,
                    "variant_id": row["id"],
                    "variant": row["вариант"],
                    "price_rub": pr["price_rub"] if pr else None,
                    "warehouses": offers_info["stocks"].get(key, {}),
                })

        return clip(
            json.dumps(
                {
                    "ok": True,
                    "source": source,
                    "as_of_msk": offers_info["as_of_msk"],
                    "count": len(out_items),
                    "items": out_items,
                    "unresolved": unresolved,
                },
                ensure_ascii=False,
                default=str,
            )
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def onec_report(kind: str = "sales", start: str = "", end: str = "") -> str:
    """Read live 1C aggregate turnover report ('sales' or 'purchases') for a date range (YYYY-MM-DD, <= 366 days).

    Args:
        kind: "sales" (продажи) or "purchases" (закупки).
        start: Start date YYYY-MM-DD (defaults to first day of current MSK month).
        end: End date YYYY-MM-DD (defaults to today in MSK).
    """
    try:
        k = (kind or "sales").strip().lower()
        if k not in {"sales", "purchases"}:
            return fail("kind must be 'sales' or 'purchases'")
        today = datetime.now(MSK).date()
        end_d = date.fromisoformat(end.strip()) if (end or "").strip() else today
        start_d = date.fromisoformat(start.strip()) if (start or "").strip() else end_d.replace(day=1)
        if end_d > today:
            return fail(f"end date {end_d.isoformat()} cannot be in the future (today {today.isoformat()})")
        if not 0 <= (end_d - start_d).days < 366:
            return fail("report range must be 1..366 days with start <= end")

        data = READER.get_json(
            "/v1/report",
            {"kind": k, "start": start_d.isoformat(), "end": end_d.isoformat()},
            timeout=25.0,
        )
        qty = _decimal_or_none(data.get("quantity"))
        amt = _decimal_or_none(data.get("amount"))
        return ok(
            source="live_1c",
            kind=k,
            label_ru="Продажи" if k == "sales" else "Закупки",
            start=data.get("start", start_d.isoformat()),
            end=data.get("end", end_d.isoformat()),
            quantity=_fmt_num(qty),
            amount_rub=_fmt_num(amt),
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def onec_order(number: str, year: str = "") -> str:
    """Look up a live 1C customer order (ЗаказПокупателя) by 1C or website order number.

    Args:
        number: Exact 1C or website order number (1..32 chars, contains at least one digit).
        year: 4-digit year YYYY (defaults to current MSK year).
    """
    try:
        num = (number or "").strip()
        if not re.fullmatch(r"[A-Za-zА-Яа-яЁё0-9-]{1,32}", num) or not re.search(r"[0-9]", num):
            return fail("order number must be 1..32 alphanumeric/dash chars containing at least one digit")
        today_year = datetime.now(MSK).year
        yr = (year or "").strip() or str(today_year)
        if not re.fullmatch(r"[0-9]{4}", yr) or not (1900 <= int(yr) <= today_year):
            return fail(f"year must be between 1900 and {today_year}")

        data = READER.get_json("/v1/order", {"number": num, "year": yr}, timeout=20.0)
        res = data.get("result")
        if res in {"missing", "ambiguous"}:
            return ok(source="live_1c", result=res, number=num, year=yr)
        amt = _decimal_or_none(data.get("amount"))
        return ok(
            source="live_1c",
            result="found",
            number=data.get("number"),
            site_number=data.get("site_number"),
            order_date=data.get("order_date"),
            status=data.get("status"),
            cancelled=data.get("cancelled") == "1",
            amount_rub=_fmt_num(amt),
            payment=data.get("payment") or "",
            delivery=data.get("delivery") or "",
            items=data.get("items") or [],
            truncated=bool(data.get("truncated")),
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


_DEFAULT_READER_ENTITIES = {
    "Catalog_Номенклатура",
    "Catalog_ХарактеристикиНоменклатуры",
    "Catalog_Склады",
    "Catalog_ВидыЦен",
    "Document_ЗаказПокупателя",
    "AccumulationRegister_ТоварыНаСкладах",
}


def _use_reader_odata() -> bool:
    return BASE == "reader://odata" or (not BASE and READER.is_configured())


def _odata_allowed() -> set[str]:
    if ALLOWED:
        return ALLOWED
    if _use_reader_odata():
        return set(_DEFAULT_READER_ENTITIES)
    return set()


def _hydrate_warehouse_rows(entity: str, rows: Any) -> Any:
    if entity != "Catalog_Склады" or not _use_reader_odata():
        return rows
    store_names = {uid.lower(): name for name, uid in READER.stores_map().items()}
    if isinstance(rows, dict):
        rk = str(rows.get("Ref_Key") or "").lower()
        if rk in store_names and (not rows.get("Description") or str(rows.get("Description", "")).startswith("<Объект не найден>")):
            rows["Description"] = store_names[rk]
        return rows
    if isinstance(rows, list):
        for r in rows:
            if isinstance(r, dict):
                rk = str(r.get("Ref_Key") or "").lower()
                if rk in store_names and (not r.get("Description") or str(r.get("Description", "")).startswith("<Объект не найден>")):
                    r["Description"] = store_names[rk]
    return rows


def _client() -> httpx.Client:
    if not BASE or BASE == "reader://odata":
        raise RuntimeError("ONEC_BASE is not set")
    auth = (USER, PASSWORD) if USER else None
    return httpx.Client(
        base_url=BASE,
        auth=auth,
        timeout=TIMEOUT,
        headers={"Accept": "application/json"},
    )


def _entity(name: str) -> str:
    entity = (name or "").strip()
    if not entity:
        raise ValueError("entity is required")
    allowed = _odata_allowed()
    if not allowed:
        raise PermissionError(
            "ONEC_ENTITIES is empty; the server refuses every entity until an allowlist is set"
        )
    if entity not in allowed:
        raise PermissionError(
            f"entity {entity!r} is not in ONEC_ENTITIES; allowed: {sorted(allowed)}"
        )
    if not re.fullmatch(r"[A-Za-zА-Яа-я0-9_]+", entity):
        raise ValueError(f"entity name rejected: {entity!r}")
    return entity


@mcp.tool()
def onec_entities() -> str:
    """List the OData entity sets this server exposes to the model."""
    try:
        if _use_reader_odata():
            st, xml = READER.request_raw("/odata/$metadata", timeout=20.0)
            if st >= 400:
                return fail(f"HTTP {st}", body=clip(xml, 1000))
        else:
            with _client() as client:
                response = client.get("/$metadata")
                response.raise_for_status()
                xml = response.text
        found = sorted(set(re.findall(r'EntitySet\s+Name="([^"]+)"', xml)))
        allowed = _odata_allowed()
        visible = [e for e in found if not allowed or e in allowed]
        return ok(
            total=len(found),
            allowed=sorted(allowed) if allowed else "all",
            entities=visible[:400],
            transport="mtls_reader" if _use_reader_odata() else "odata_http",
            note="empty allowed list means the server refuses every entity",
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def onec_query(
    entity: str,
    select: str = "",
    filter: str = "",
    orderby: str = "",
    top: int = 50,
    expand: str = "",
) -> str:
    """Read rows from one 1C OData entity set.

    Args:
        entity: Entity set name from onec_entities, e.g. Catalog_Номенклатура.
        select: Comma-separated field list. Ask for what you need; empty returns everything.
        filter: OData $filter expression, e.g. "DeletionMark eq false".
        orderby: OData $orderby, e.g. "Date desc".
        top: Row limit, capped by ONEC_MAX_ROWS.
        expand: Comma-separated navigation properties to expand.
    """
    try:
        name = _entity(entity)
        limit = max(1, min(int(top), MAX_ROWS))
        params: dict[str, Any] = {"$top": limit, "$format": "json"}
        if select:
            params["$select"] = select
        if filter:
            params["$filter"] = filter
        if orderby:
            params["$orderby"] = orderby
        if expand:
            params["$expand"] = expand

        if _use_reader_odata():
            st, body_text = READER.request_raw(f"/odata/{name}", params=params, timeout=25.0)
            if st >= 400:
                return fail(
                    f"HTTP {st}",
                    entity=name,
                    body=clip(body_text, 2000),
                    hint=(
                        "1C OData rejected this query (check $filter/$select/$orderby syntax). "
                        "Do not retry identical arguments; simplify $filter or use onec_search/onec_offers/onec_report for catalog/stock lookups."
                    ),
                )
            payload = json.loads(body_text)
        else:
            with _client() as client:
                response = client.get(f"/{name}", params=params)
                if response.status_code >= 400:
                    return fail(
                        f"HTTP {response.status_code}",
                        entity=name,
                        body=clip(response.text, 2000),
                        hint=(
                            "1C OData rejected this query (check $filter/$select/$orderby syntax). "
                            "Do not retry identical arguments; simplify $filter or use onec_search/onec_offers/onec_report for catalog/stock lookups."
                        ),
                    )
                payload = response.json()

        rows = _hydrate_warehouse_rows(name, payload.get("value", payload))
        return clip(
            json.dumps(
                {
                    "ok": True,
                    "entity": name,
                    "rows": len(rows) if isinstance(rows, list) else 1,
                    "data": rows,
                },
                ensure_ascii=False,
                default=str,
            )
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", entity=entity)


_GUID_KEY_RE = re.compile(
    r"^guid'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'$"
)


def _odata_key_suffix(key: str) -> str:
    raw_key = (key or "").strip()
    if not raw_key:
        raise ValueError("key is required")
    if raw_key.startswith("guid'"):
        if not _GUID_KEY_RE.fullmatch(raw_key):
            raise ValueError(f"invalid OData GUID key: {raw_key!r}")
        return f"({raw_key})"
    if any(ch in raw_key for ch in ("/", "\\", "?", "#", "\r", "\n", "\x00")):
        raise ValueError(f"invalid characters in OData key: {raw_key!r}")
    escaped = quote(raw_key.replace("'", "''"), safe="-_.'")
    return f"('{escaped}')"


@mcp.tool()
def onec_get(entity: str, key: str) -> str:
    """Read one record by its 1C OData key.

    Args:
        entity: Entity set name.
        key: Key value, or a Ref_Key GUID. GUID form uses the OData key syntax.
    """
    try:
        name = _entity(entity)
        raw_key = (key or "").strip()
        if not raw_key:
            return fail("key is required")
        suffix = _odata_key_suffix(raw_key)
        if _use_reader_odata():
            st, body_text = READER.request_raw(f"/odata/{name}{suffix}", params={"$format": "json"}, timeout=20.0)
            if st == 404:
                return fail("not found", entity=name, key=raw_key)
            if st >= 400:
                return fail(f"HTTP {st}", body=clip(body_text, 2000))
            item = _hydrate_warehouse_rows(name, json.loads(body_text))
            return clip(json.dumps(item, ensure_ascii=False, default=str))

        with _client() as client:
            response = client.get(f"/{name}{suffix}", params={"$format": "json"})
            if response.status_code == 404:
                return fail("not found", entity=name, key=raw_key)
            if response.status_code >= 400:
                return fail(f"HTTP {response.status_code}", body=clip(response.text, 2000))
            return clip(json.dumps(response.json(), ensure_ascii=False, default=str))
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", entity=entity, key=key)


@mcp.tool()
def onec_create(entity: str, payload: str) -> str:
    """Create a record via OData. Refused unless ONEC_ALLOW_WRITE=1 on the server.

    Args:
        entity: Entity set name.
        payload: JSON object with the fields 1C expects.
    """
    if not ALLOW_WRITE:
        return fail("write is disabled (ONEC_ALLOW_WRITE=0); this is read-only by design")
    try:
        name = _entity(entity)
        body = json.loads(payload)
        if not isinstance(body, dict):
            return fail("payload must be a JSON object")
        with _client() as client:
            response = client.post(
                f"/{name}", json=body, headers={"Content-Type": "application/json"}
            )
            if response.status_code >= 400:
                return fail(f"HTTP {response.status_code}", body=clip(response.text, 2000))
            return ok(status=response.status_code, body=clip(response.text, 4000))
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", entity=entity)


@mcp.tool()
def onec_update(entity: str, key: str, patch: str) -> str:
    """Patch fields on an existing record via OData. Refused unless ONEC_ALLOW_WRITE=1.

    Args:
        entity: Entity set name.
        key: Record key or Ref_Key GUID.
        patch: JSON object with only the fields to change.
    """
    if not ALLOW_WRITE:
        return fail("write is disabled (ONEC_ALLOW_WRITE=0); this is read-only by design")
    try:
        name = _entity(entity)
        raw_key = (key or "").strip()
        if not raw_key:
            return fail("key is required")
        body = json.loads(patch)
        if not isinstance(body, dict):
            return fail("patch must be a JSON object")
        suffix = _odata_key_suffix(raw_key)
        with _client() as client:
            response = client.patch(
                f"/{name}{suffix}", json=body, headers={"Content-Type": "application/json"}
            )
            if response.status_code in {200, 204}:
                return ok(status=response.status_code)
            return fail(f"HTTP {response.status_code}", body=clip(response.text, 2000))
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", entity=entity, key=key)


if __name__ == "__main__":
    run_mcp_http(mcp, host=env("MCP_HOST", "127.0.0.1"), port=env_int("ONEC_PORT", 9103))
