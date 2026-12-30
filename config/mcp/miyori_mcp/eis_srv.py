"""EIS HARD-PRO MCP server: diagnostics, catalog/MODX/POS/MP inspection, product image search, and gated management."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import wraps
import html
import ipaddress
import json
import logging
import re
import socket
import time
from typing import Any
from urllib.parse import quote_plus, urlsplit

import httpx
from mcp.server.fastmcp import FastMCP

from .common import clip, env, env_flag, env_int, fail, mcp_transport_security, ok, run_mcp_http

mcp = FastMCP(
    "miyori-eis",
    host=env("MCP_HOST", "127.0.0.1"),
    port=env_int("EIS_MCP_PORT", 9106),
    stateless_http=True,
    transport_security=mcp_transport_security(),
)

BASE = env("EIS_BASE_URL").rstrip("/")
TOKEN = env("EIS_AGENT_API_TOKEN")
TIMEOUT = max(5, env_int("EIS_TIMEOUT", 30))
ALLOW_WRITE = env_flag("EIS_ALLOW_WRITE", False)

_WAREHOUSE_ALIASES = {
    "sevastopol": "2c8c5ad8-9b1b-11e9-8950-bc5ff42b2249",
    "севастополь": "2c8c5ad8-9b1b-11e9-8950-bc5ff42b2249",
    "сев": "2c8c5ad8-9b1b-11e9-8950-bc5ff42b2249",
    "simferopol": "e670cac0-a1bb-11eb-a041-0c9d927ffc6e",
    "симферополь": "e670cac0-a1bb-11eb-a041-0c9d927ffc6e",
    "симф": "e670cac0-a1bb-11eb-a041-0c9d927ffc6e",
}
_VALID_STATES = frozenset({"all", "draft", "adopted", "approved", "unpublished"})
_VALID_MOD_ACTIONS = frozenset({"approve", "unpublish", "draft"})
_VALID_MP_VIEWS = frozenset({"overview", "stocks", "orders", "by-barcodes"})
_VQD_RE = re.compile(r'vqd=(?:["\']?)([0-9-]+)(?:["\']?)')
_BING_IUSC_M_RE = re.compile(r'class="iusc"[^>]*\bm=(?:"(\{.*?\})"|\'(\{.*?\})\')')
_BING_MURL_RE = re.compile(r'"murl":"(https?:\\?/\\?/[^"]+)"')
_BING_T_RE = re.compile(r'"t":"([^"]*)"')
_YANDEX_ORIG_RE = re.compile(r'"origUrl":"(https?:\\?/\\?/[^"]+)"')
_YANDEX_SNIPPET_URL_RE = re.compile(r'"snippet":\{[^}]*?"url":"(https?:\\?/\\?/[^"]+)"')
_YANDEX_SNIPPET_TITLE_RE = re.compile(r'"snippet":\{[^}]*?"title":"([^"]*)"')
_YANDEX_SNIPPET_DOMAIN_RE = re.compile(r'"snippet":\{[^}]*?"domain":"([^"]*)"')
_YANDEX_GENERIC_URL_RE = re.compile(r'"url":"(https?:\\?/\\?/[^"]+)"')
_IMAGE_BAD_DOMAINS = (
    "shutterstock.com",
    "depositphotos.com",
    "istockphoto.com",
    "gettyimages.com",
    "dreamstime.com",
    "123rf.com",
    "alamy.com",
    "amediateka.ru",
    "kinopoisk.ru",
)
_MARKETPLACE_DOMAINS = (
    "ozon.ru",
    "ozone.ru",
    "wildberries.ru",
    "wildberries.by",
    "wbbasket.ru",
    "market.yandex.ru",
    "megamarket.ru",
    "sbermegamarket.ru",
    "avito.ru",
    "uzum.uz",
    "lalafo.kg",
    "youla.ru",
    "aliexpress.",
)
_BRAND_OFFICIAL_DOMAINS = (
    "ragefightgear.ru",
    "ragefightgear.com",
    "venum.com",
    "venum.ru",
    "clinch.ru",
    "clinchgear",
    "greenhill.ru",
    "greenhillsports.com",
    "ultimatumboxing.com",
    "ultimatum.store",
    "reyvel.ru",
    "fairtex.com",
    "twinsfightgear",
    "hayabusafight.com",
    "everlast.com",
    "everlast.ru",
    "tatamifightwear.com",
    "rdxsports",
    "leone1947",
    "rivalboxing",
    "topkingboxing",
    "asics.com",
    "asics.ru",
    "ringhorns",
    "badboy.com",
    "hard-pro.ru",
)
_SPECIALIST_STORE_DOMAINS = (
    "fightwear",
    "octagon",
    "realpuncher",
    "sportmile",
    "boets-",
    "fight-evolution",
    "combatmarkt",
    "mmawear",
    "fightexpress",
    "sportfighter",
    "atakasport",
    "lidsport",
    "filippov-dynasty",
    "спортфайтер",
    "спортбоец",
    "купи-спорт",
    "xn--80aklsehdbmct.xn--p1ai",
)
_GENERIC_QUERY_TOKENS = frozenset({
    "для", "фото", "купить", "цена", "борцовки", "перчатки", "шорты",
    "рашгард", "шлем", "капа", "бинты", "кимоно", "рюкзак", "сумка",
    "щитки", "россии", "союз", "крабы", "боксерки", "единоборств",
})
_CATEGORY_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("борцовк", "wrestling shoes"),
        ("борцов", "wrestling", "обув", "shoes", "falcon", "боксерк"),
        ("перчатк", "gloves", "шлем", "helmet", "шорты", "shorts", "рашгард", "rashguard", "капа", "mouthguard", "бинт", "wraps"),
    ),
    (
        ("боксерк", "boxing shoes"),
        ("боксерк", "boxing shoes", "shoes", "обув", "борцовк"),
        ("перчатк", "gloves", "шлем", "helmet", "шорты", "shorts", "рашгард", "rashguard", "капа", "mouthguard"),
    ),
    (
        ("перчатк", "шингарт", "краги", "gloves"),
        ("перчатк", "шингарт", "краги", "gloves", "mma"),
        ("борцовк", "боксерк", "шорты", "shorts", "шлем", "helmet", "рюкзак", "backpack", "рашгард", "rashguard"),
    ),
    (
        ("шлем", "helmet", "headgear"),
        ("шлем", "helmet", "headgear"),
        ("перчатк", "gloves", "борцовк", "боксерк", "шорты", "shorts", "рашгард", "rashguard"),
    ),
    (
        ("рашгард", "rashguard"),
        ("рашгард", "rashguard", "компрессион"),
        ("перчатк", "gloves", "борцовк", "боксерк", "шлем", "helmet", "капа", "mouthguard"),
    ),
    (
        ("шорты", "shorts"),
        ("шорт", "shorts"),
        ("перчатк", "gloves", "борцовк", "боксерк", "шлем", "helmet", "капа", "mouthguard"),
    ),
    (
        ("капа", "mouthguard"),
        ("кап", "mouthguard"),
        ("перчатк", "gloves", "борцовк", "шорты", "шлем"),
    ),
    (
        ("бинт", "wraps"),
        ("бинт", "wraps"),
        ("борцовк", "шорты", "шлем", "рюкзак"),
    ),
    (
        ("кимоно", "добок", "gi"),
        ("кимоно", "добок", "дзюдоги", "gi"),
        ("перчатк", "gloves", "борцовк", "шлем", "капа"),
    ),
    (
        ("рюкзак", "сумка", "backpack", "bag"),
        ("рюкзак", "сумк", "баул", "backpack", "bag"),
        ("перчатк", "gloves", "борцовк", "шлем", "капа"),
    ),
    (
        ("щитк", "защита голен", "футы", "shin"),
        ("голен", "щитк", "фут", "shin"),
        ("перчатк", "gloves", "борцовк", "шлем", "рашгард"),
    ),
)


def _base_url() -> str:
    return (env("EIS_BASE_URL") or BASE).rstrip("/")


def _token() -> str:
    return env("EIS_AGENT_API_TOKEN") or TOKEN


def _allow_write() -> bool:
    return env_flag("EIS_ALLOW_WRITE", ALLOW_WRITE)


def _timeout() -> int:
    return max(5, env_int("EIS_TIMEOUT", TIMEOUT))


def _resolve_warehouse(raw: str) -> str:
    clean = (raw or "").strip().lower()
    if not clean:
        return _WAREHOUSE_ALIASES["sevastopol"]
    return _WAREHOUSE_ALIASES.get(clean, (raw or "").strip())


_MAX_EIS_RESPONSE_BYTES = 8 * 1024 * 1024


def _parse_int(
    value: Any,
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
):
    if value is None or isinstance(value, bool):
        return None, f"{name} must be an integer"
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
        parsed = int(value.strip())
    else:
        return None, f"{name} must be an integer"
    if minimum is not None and parsed < minimum:
        if minimum == 1 and maximum is None:
            return None, f"{name} must be a positive integer"
        if minimum == 0 and maximum is None:
            return None, f"{name} must be non-negative"
        if maximum is not None:
            return None, f"{name} must be between {minimum} and {maximum}"
        return None, f"{name} must be at least {minimum}"
    if maximum is not None and parsed > maximum:
        if minimum is not None:
            return None, f"{name} must be between {minimum} and {maximum}"
        return None, f"{name} must be at most {maximum}"
    return parsed, None


def _request_headers():
    # FastMCP binds the HTTP request to each call. Credentials must never be
    # tool arguments, shared client defaults or process-wide mutable state.
    try:
        return mcp.get_context().request_context.request.headers
    except (AttributeError, LookupError, ValueError):
        return {}


def _call_eis(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float | None = None,
    reader_only: bool = False,
) -> tuple[bool, Any]:
    base = _base_url()
    incoming = _request_headers()
    reader = incoming.get("x-eis-reader-token")
    if reader_only or reader is not None:
        if not reader or not reader_only or method != "GET":
            return False, "Employee authorization required"
        try:
            target = urlsplit(base)
            local = target.hostname in {"localhost", "127.0.0.1", "::1"}
            if (not target.hostname or target.username or target.password or target.query or target.fragment
                    or (target.scheme != "https" and not (local and target.scheme == "http"))):
                return False, "Invalid employee API origin"
        except ValueError:
            return False, "Invalid employee API origin"
        tok = reader
    else:
        tok = _token()
    if not base or not tok:
        return False, "EIS MCP is not configured (set EIS_BASE_URL and EIS_AGENT_API_TOKEN)"
    url = f"{base}/api/v1/agent/eis/{path.lstrip('/')}"
    headers = {
        ("X-EIS-Reader-Token" if reader_only else "X-EIS-Agent-Token"): tok,
        "Accept": "application/json",
    }
    trace = incoming.get("traceparent", "")
    if re.fullmatch(r"00-(?!0{32}-)[0-9a-f]{32}-(?!0{16}-)[0-9a-f]{16}-[0-9a-f]{2}", trace):
        headers["traceparent"] = trace
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    status_code = 0
    raw_text = ""
    parsed_data: Any = None
    has_parsed = False
    try:
        with httpx.Client(timeout=timeout or _timeout(), follow_redirects=False, trust_env=False) as client:
            if hasattr(client, "stream"):
                with client.stream(
                    method.upper(), url, params=clean_params or None, json=payload, headers=headers
                ) as resp:
                    status_code = int(resp.status_code)
                    cl_hdr = (resp.headers.get("content-length") if getattr(resp, "headers", None) is not None else None) or ""
                    if cl_hdr.strip().isdigit() and int(cl_hdr.strip()) > _MAX_EIS_RESPONSE_BYTES:
                        return False, f"EIS response exceeded {_MAX_EIS_RESPONSE_BYTES} byte limit"
                    buf = bytearray()
                    for chunk in resp.iter_bytes():
                        if not chunk:
                            continue
                        buf.extend(chunk)
                        if len(buf) > _MAX_EIS_RESPONSE_BYTES:
                            return False, f"EIS response exceeded {_MAX_EIS_RESPONSE_BYTES} byte limit"
                    raw_text = bytes(buf).decode("utf-8", errors="replace")
            else:
                resp = client.request(
                    method.upper(), url, params=clean_params or None, json=payload, headers=headers
                )
                status_code = int(resp.status_code)
                raw_bytes = getattr(resp, "content", None)
                if isinstance(raw_bytes, (bytes, bytearray)):
                    if len(raw_bytes) > _MAX_EIS_RESPONSE_BYTES:
                        return False, f"EIS response exceeded {_MAX_EIS_RESPONSE_BYTES} byte limit"
                    raw_text = bytes(raw_bytes).decode("utf-8", errors="replace")
                else:
                    raw_text = str(getattr(resp, "text", "") or "")
                    if len(raw_text.encode("utf-8", errors="replace")) > _MAX_EIS_RESPONSE_BYTES:
                        return False, f"EIS response exceeded {_MAX_EIS_RESPONSE_BYTES} byte limit"
                    try:
                        parsed_data = resp.json()
                        has_parsed = True
                    except ValueError:
                        pass
    except httpx.HTTPError as exc:
        return False, f"EIS connection error: {type(exc).__name__}"

    if has_parsed:
        data = parsed_data
    else:
        try:
            data = json.loads(raw_text)
        except ValueError:
            data = {"raw": clip(raw_text, 4000)}

    if not 200 <= status_code < 300:
        if reader_only:
            return False, "access_denied" if status_code in (401, 403, 404) else "eis_unavailable"
        detail = data.get("detail") if isinstance(data, dict) else None
        return False, f"EIS HTTP {status_code}: {detail or str(data)[:400]}"
    return True, data


def _require_write_gate() -> str | None:
    if not _allow_write():
        return "EIS writes are disabled (set EIS_ALLOW_WRITE=1 to allow catalog updates)"
    return None


def _is_usable_image_url(url: str) -> bool:
    low = (url or "").strip().lower()
    if not (low.startswith("https://") or low.startswith("http://")):
        return False
    if low.endswith(".svg") or ".svg?" in low:
        return False
    if any(bad in low for bad in _IMAGE_BAD_DOMAINS):
        return False
    return True


def _search_ddg_images(query: str, max_results: int) -> list[dict[str, Any]]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    with httpx.Client(timeout=20.0, follow_redirects=True, headers=headers) as client:
        r0 = client.get(f"https://duckduckgo.com/?q={quote_plus(query)}&iax=images&ia=images")
        m = _VQD_RE.search(r0.text)
        if not m:
            return []
        vqd = m.group(1)
        r1 = client.get(
            "https://duckduckgo.com/i.js",
            params={"l": "ru-ru", "o": "json", "q": query, "vqd": vqd, "f": ",,,", "p": "1"},
            headers={**headers, "Referer": "https://duckduckgo.com/"},
        )
        if r1.status_code != 200:
            return []
        data = r1.json()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in data.get("results") or []:
        img = str(row.get("image") or "").strip()
        if not _is_usable_image_url(img) or img in seen:
            continue
        w = int(row.get("width") or 0)
        h = int(row.get("height") or 0)
        if (w and w < 250) or (h and h < 250):
            continue
        seen.add(img)
        out.append({
            "title": str(row.get("title") or "").strip()[:160],
            "image_url": img,
            "source_url": str(row.get("url") or "").strip(),
            "width": w or None,
            "height": h or None,
        })
        if len(out) >= max_results:
            break
    return out


def _norm_search_text(raw: str) -> str:
    return (raw or "").casefold().replace("ё", "е")


def _parse_bing_iusc_items(body: str, max_raw: int = 36) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in _BING_IUSC_M_RE.finditer(body):
        raw_json = m.group(1) or m.group(2) or ""
        try:
            meta = json.loads(raw_json)
        except ValueError:
            continue
        raw_url = str(meta.get("murl") or "").replace("\\/", "/").strip()
        if not _is_usable_image_url(raw_url) or raw_url in seen:
            continue
        seen.add(raw_url)
        out.append({
            "title": str(meta.get("t") or "").strip()[:160],
            "image_url": raw_url,
            "source_url": str(meta.get("purl") or "").strip(),
            "width": None,
            "height": None,
        })
        if len(out) >= max_raw:
            break
    if out:
        return out
    for m in _BING_MURL_RE.finditer(body):
        raw_url = m.group(1).replace("\\/", "/").strip()
        if not _is_usable_image_url(raw_url) or raw_url in seen:
            continue
        seen.add(raw_url)
        window = body[max(0, m.start() - 120): min(len(body), m.end() + 240)]
        tm = _BING_T_RE.search(window)
        out.append({
            "title": tm.group(1).strip()[:160] if tm else "",
            "image_url": raw_url,
            "source_url": "",
            "width": None,
            "height": None,
        })
        if len(out) >= max_raw:
            break
    return out


def _search_bing_images(query: str, max_results: int) -> list[dict[str, Any]]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
    }
    url = f"https://www.bing.com/images/search?q={quote_plus(query)}&mkt=ru-RU&setlang=ru&cc=RU&form=HDRSC3"
    with httpx.Client(timeout=20.0, follow_redirects=True, headers=headers) as client:
        r = client.get(url)
        if r.status_code != 200:
            return []
        body = html.unescape(r.text)
    return _parse_bing_iusc_items(body, max_raw=max(max_results * 5, 24))


def _decode_domain(raw_url: str, raw_domain: str = "") -> str:
    dom = (raw_domain or "").strip().lower()
    if not dom and raw_url:
        try:
            dom = (urlsplit(raw_url).hostname or "").strip().lower()
        except ValueError:
            dom = ""
    if dom.startswith("www."):
        dom = dom[4:]
    if "xn--" in dom:
        try:
            dom = dom.encode("ascii").decode("idna")
        except Exception:
            pass
    return dom


def _classify_source(source_url: str, image_url: str, query_tokens: list[str], domain_override: str = "") -> tuple[str, str]:
    dom = _decode_domain(source_url or image_url, domain_override)
    hay = f"{dom} {(source_url or '').lower()} {(image_url or '').lower()}"
    if any(mp in hay for mp in _MARKETPLACE_DOMAINS):
        return "marketplace", dom
    if any(br in hay for br in _BRAND_OFFICIAL_DOMAINS):
        return "official", dom
    brand_tokens = [t for t in query_tokens if len(t) >= 4 and t not in _GENERIC_QUERY_TOKENS]
    if dom and any(bt in dom for bt in brand_tokens):
        return "official", dom
    if any(st in hay for st in _SPECIALIST_STORE_DOMAINS):
        return "store", dom
    if source_url:
        return "store", dom
    return "marketplace", dom


def _search_yandex_images(query: str, max_results: int) -> list[dict[str, Any]]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
    }
    with httpx.Client(timeout=20.0, follow_redirects=True, headers=headers) as client:
        r = client.get(f"https://yandex.ru/images/search?text={quote_plus(query)}")
        if r.status_code != 200 or "captcha" in r.text.lower():
            return []
        body = html.unescape(r.text)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in _YANDEX_ORIG_RE.finditer(body):
        raw_url = m.group(1).replace("\\/", "/").strip()
        if not _is_usable_image_url(raw_url) or raw_url in seen:
            continue
        seen.add(raw_url)
        window = body[max(0, m.start() - 500): min(len(body), m.end() + 900)]
        source_url = ""
        sm = _YANDEX_SNIPPET_URL_RE.search(window)
        if sm:
            cand_src = sm.group(1).replace("\\/", "/").strip()
            if cand_src.startswith(("http://", "https://")):
                source_url = cand_src
        if not source_url:
            for gm in _YANDEX_GENERIC_URL_RE.finditer(window):
                cand_src = gm.group(1).replace("\\/", "/").strip()
                low_src = cand_src.lower()
                if (
                    cand_src != raw_url
                    and cand_src.startswith(("http://", "https://"))
                    and "yandex." not in low_src
                    and not low_src.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))
                ):
                    source_url = cand_src
                    break
        tm = _YANDEX_SNIPPET_TITLE_RE.search(window)
        title = tm.group(1).strip()[:160] if tm else ""
        dm = _YANDEX_SNIPPET_DOMAIN_RE.search(window)
        domain = _decode_domain(source_url or raw_url, dm.group(1) if dm else "")
        out.append({
            "title": title,
            "image_url": raw_url,
            "source_url": source_url,
            "source_domain": domain,
            "width": None,
            "height": None,
        })
        if len(out) >= max(max_results * 5, 24):
            break
    return out


def _filter_and_rank_images(
    query: str,
    candidates: list[dict[str, Any]],
    max_results: int,
) -> list[dict[str, Any]]:
    q_norm = _norm_search_text(query)
    tokens = [tok for tok in re.findall(r"[a-zа-я0-9]{2,}", q_norm) if tok not in {"для", "фото", "купить", "цена"}]

    expected_terms: tuple[str, ...] = ()
    conflict_terms: tuple[str, ...] = ()
    for q_triggers, exp, conf in _CATEGORY_RULES:
        if any(tr in q_norm for tr in q_triggers):
            expected_terms = exp
            conflict_terms = conf
            break

    scored: list[tuple[int, int, dict[str, Any]]] = []
    seen_base: set[str] = set()
    for idx, item in enumerate(candidates):
        url = str(item.get("image_url") or "").strip()
        if not _is_usable_image_url(url):
            continue
        base_url = url.split("?", 1)[0].lower()
        if base_url in seen_base:
            continue
        seen_base.add(base_url)

        src_url = str(item.get("source_url") or "").strip()
        hay = _norm_search_text(f"{item.get('title') or ''} {src_url} {url}")
        if conflict_terms:
            has_conflict = any(cf in hay for cf in conflict_terms)
            has_expected = any(ex in hay for ex in expected_terms)
            if has_conflict and not has_expected:
                continue

        kind, domain = _classify_source(src_url, url, tokens, str(item.get("source_domain") or ""))
        score = 0
        for tok in tokens:
            if tok in hay:
                score += 4
        if expected_terms and any(ex in hay for ex in expected_terms):
            score += 6
        if kind == "official":
            score += 12
        elif kind == "store":
            score += 6
        else:
            score -= 5

        enriched = dict(item)
        enriched["source_kind"] = kind
        if domain:
            enriched["source_domain"] = domain
        scored.append((score, -idx, enriched))

    scored.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
    non_mp_total = sum(1 for _, _, it in scored if it.get("source_kind") != "marketplace")
    mp_cap = 1 if non_mp_total >= 3 else max_results

    selected: list[dict[str, Any]] = []
    deferred_mp: list[dict[str, Any]] = []
    domain_counts: dict[str, int] = {}
    mp_used = 0

    for _, _, item in scored:
        dom = str(item.get("source_domain") or "")
        if dom and domain_counts.get(dom, 0) >= 2:
            continue
        if item.get("source_kind") == "marketplace":
            if mp_used >= mp_cap:
                deferred_mp.append(item)
                continue
            mp_used += 1
        if dom:
            domain_counts[dom] = domain_counts.get(dom, 0) + 1
        selected.append(item)
        if len(selected) >= max_results:
            return selected

    for item in deferred_mp:
        dom = str(item.get("source_domain") or "")
        if dom and domain_counts.get(dom, 0) >= 2:
            continue
        if dom:
            domain_counts[dom] = domain_counts.get(dom, 0) + 1
        selected.append(item)
        if len(selected) >= max_results:
            break
    return selected


@mcp.tool()
def eis_overview() -> str:
    """Get EIS HARD-PRO operational overview: 1C sync health, catalog moderation counts, CommerceML exchange state, WB/Ozon summary, and active alerts."""
    success, data = _call_eis("GET", "/overview")
    if not success:
        return fail(str(data))
    return ok(overview=data)


@mcp.tool()
def eis_diagnostics(limit: int = 20) -> str:
    """Diagnose EIS errors and mismatches: quarantined stock snapshots, pending/shortage outbox orders, title/description conflicts, in-stock products missing media, awaiting moderation, failed CommerceML exchanges, and WB/Ozon error buckets."""
    try:
        lim, err = _parse_int(limit if limit is not None else 20, "limit", minimum=1, maximum=50)
        if err or lim is None:
            return fail(err or "limit must be between 1 and 50")
        success, data = _call_eis("GET", "/diagnostics", params={"limit": lim})
        if not success:
            return fail(str(data))
        return ok(diagnostics=data)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


_CITIES = {"simferopol", "sevastopol"}
_ITEM_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_#.-]{0,95}")
_REASONS = {"out_of_stock", "reserved", "unlinked", "stale", "no_photo", "mismatch", "ok"}


def _reader_get(path: str, params: dict) -> tuple[bool, Any, float]:
    # This is the nested HTTP duration, excluding MCP setup, transport and decoding.
    start = time.perf_counter()
    success, data = _call_eis("GET", path, reader_only=True, params=params)
    return success, data, round((time.perf_counter() - start) * 1000, 2)


def _reader_item(row: dict) -> dict:
    """Project only catalog labels and identifiers, never the full employee card."""
    if not isinstance(row, dict):
        raise ValueError
    pid, size = row.get("product_id"), row.get("size_oz")
    variant, model = row.get("variant_id"), row.get("model")
    if (type(pid) is not int or pid <= 0 or type(size) is not int or not 1 <= size <= 100
            or not isinstance(variant, str) or not _ITEM_ID.fullmatch(variant)
            or not isinstance(model, str) or not re.fullmatch(r"[\w .-]{1,80}", model) or not model.strip()):
        raise ValueError
    return {"product_id": pid, "variant_id": variant, "size_oz": size, "model": model}


def _catalog_tool(fn):
    # FastMCP calls a sync tool on its event loop. A cancelled read can still
    # be in flight, so isolate the blocking HTTP call with its request context.
    @wraps(fn)
    async def invoke(**kwargs):
        return await asyncio.to_thread(fn, **kwargs)

    mcp.tool()(invoke)
    return fn


@_catalog_tool
def eis_search_products(
    q: str = "",
    state: str = "all",
    in_stock_only: bool = False,
    missing_media: bool = False,
    has_media: bool = False,
    content_conflict: bool = False,
    limit: int = 20,
    offset: int = 0,
    city: str = "",
    size_oz: int | None = None,
    max_rub: int | None = None,
    for_check: bool = False,
) -> str:
    """Search EIS products. Employee selection requires a city, optional model q, size_oz and inclusive max_rub. Use for_check only to inspect a specific variant, including unavailable stock."""
    if city or size_oz is not None or max_rub is not None or for_check:
        if city not in _CITIES or any(v is not None and (type(v) is not int or v < 1) for v in (size_oz, max_rub)):
            return fail("invalid_filters")
        success, data, eis_ms = _reader_get("/selection", {
            "city": city, "q": q, "size_oz": size_oz, "max_rub": max_rub,
            "for_check": str(for_check).lower(), "limit": 20,
        })
        if not success:
            return fail(str(data), eis_ms=eis_ms)
        if not isinstance(data, dict) or data.get("unknown") is True:
            return fail("eis_unavailable", eis_ms=eis_ms)
        rows = data.get("items")
        if not isinstance(rows, list) or len(rows) > 20:
            return fail("invalid_selection", eis_ms=eis_ms)
        try:
            items = []
            for row in rows:
                item = _reader_item(row)
                price = row.get("price")
                if (type(price) is not int or price < 0 or row.get("city") != city
                        or (not for_check and row.get("available") is not True)
                        or (size_oz and item["size_oz"] != size_oz)
                        or (max_rub and price > max_rub)
                        or (q and item["model"].casefold() != q.casefold())):
                    return fail("invalid_selection", eis_ms=eis_ms)
                items.append({**item, "price": price})
            return ok(items=items, eis_ms=eis_ms)
        except ValueError:
            return fail("invalid_selection", eis_ms=eis_ms)
    st = (state or "all").strip().lower()
    if st not in _VALID_STATES:
        return fail(f"invalid state '{state}'; expected one of: {', '.join(sorted(_VALID_STATES))}")
    try:
        lim, lim_err = _parse_int(limit if limit is not None else 20, "limit", minimum=1, maximum=100)
        if lim_err or lim is None:
            return fail(lim_err or "limit must be between 1 and 100")
        off, off_err = _parse_int(offset if offset is not None else 0, "offset", minimum=0)
        if off_err or off is None:
            return fail(off_err or "offset must be non-negative")
        params = {
            "q": (q or "").strip()[:128],
            "state": st,
            "in_stock_only": str(bool(in_stock_only)).lower(),
            "missing_media": str(bool(missing_media)).lower(),
            "has_media": str(bool(has_media)).lower(),
            "content_conflict": str(bool(content_conflict)).lower(),
            "limit": lim,
            "offset": off,
        }
        success, data = _call_eis("GET", "/products", params=params)
        if not success:
            return fail(str(data))
        return ok(result=data)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@_catalog_tool
def eis_get_product(product_id: int, city: str = "", variant_id: str = "") -> str:
    """Read an EIS card. For an employee check pass both city and variant_id from selection. Return EIS's reason, check time and source. Clarify ambiguous sizes first. The legacy service call without selectors reads the full card."""
    pid, err = _parse_int(product_id, "product_id", minimum=1)
    if err or pid is None:
        return fail(err or "product_id must be a positive integer")
    if city or variant_id:
        if city not in _CITIES or not _ITEM_ID.fullmatch(variant_id):
            return fail("city_and_variant_required")
        success, data, eis_ms = _reader_get(f"/products/{pid}/availability",
                                           {"city": city, "variant_id": variant_id})
        if not success:
            return fail(str(data), eis_ms=eis_ms)
        try:
            item = _reader_item(data)
            reason, available = data["reason"], data["available"]
            checked_at = datetime.fromisoformat(data["checked_at"])
            if (item["product_id"] != pid or item["variant_id"] != variant_id or data["city"] != city
                    or not _ITEM_ID.fullmatch(data["source_id"]) or checked_at.tzinfo is None
                    or reason not in _REASONS or (available is not None and type(available) is not bool)
                    or (reason in ("stale", "unlinked", "mismatch") and available is not None)
                    or (reason == "ok" and available is not True)
                    or (reason in ("out_of_stock", "reserved", "no_photo") and available is not False)):
                return fail("invalid_check", eis_ms=eis_ms)
        except (KeyError, ValueError, TypeError):
            return fail("invalid_check", eis_ms=eis_ms)
        return ok(eis_ms=eis_ms, check={**item, "city": city, "reason": reason, "available": available,
                         "checked_at": data["checked_at"], "source_id": data["source_id"]})
    success, data = _call_eis("GET", f"/products/{pid}")
    if not success:
        return fail(str(data))
    return ok(product=data)


@mcp.tool()
def eis_list_product_photos(product_id: int, offset: int = 0, limit: int = 20) -> str:
    """List one page of existing site and EIS photos, in gallery order. Follow next_offset until null to read both sources; cover marks the current cover. Site photos have site_index (zero-based), EIS photos have media_id. All pages should have the same gallery_version; restart if it changes. Refresh the inventory after changes."""
    pid, err = _parse_int(product_id, "product_id", minimum=1)
    if err or pid is None:
        return fail(err or "product_id must be a positive integer")
    off, off_err = _parse_int(offset, "offset", minimum=0)
    if off_err or off is None:
        return fail(off_err or "offset must be non-negative")
    lim, lim_err = _parse_int(limit, "limit", minimum=1, maximum=20)
    if lim_err or lim is None:
        return fail(lim_err or "limit must be between 1 and 20")
    success, data = _call_eis("GET", f"/products/{pid}/photos", params={"offset": off, "limit": lim})
    if not success:
        return fail(str(data))
    if not isinstance(data, dict):
        return fail("EIS returned non-object response for product photos")
    if data.get("ok") is False:
        return fail(str(data.get("error") or "EIS error"))
    payload = {k: v for k, v in data.items() if k != "ok"}
    return ok(**payload)


@mcp.tool()
def eis_exchanges(limit: int = 15) -> str:
    """Inspect 1C CommerceML exchange status, last successful import, staleness, warnings, and missing barcode counts."""
    try:
        lim, err = _parse_int(limit if limit is not None else 15, "limit", minimum=1, maximum=50)
        if err or lim is None:
            return fail(err or "limit must be between 1 and 50")
        success, data = _call_eis("GET", "/exchanges", params={"limit": lim})
        if not success:
            return fail(str(data))
        return ok(exchanges=data)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def eis_pos(action: str = "sales", warehouse: str = "sevastopol", code: str = "", limit: int = 20) -> str:
    """Inspect Blackout POS: action='sales' lists recent POS checks and their 1C sync status; action='lookup' searches barcode/article stock in warehouse ('sevastopol' or 'simferopol' or UUID)."""
    try:
        act = (action or "sales").strip().lower()
        if act == "sales":
            lim, err = _parse_int(limit if limit is not None else 20, "limit", minimum=1, maximum=100)
            if err or lim is None:
                return fail(err or "limit must be between 1 and 100")
            success, data = _call_eis("GET", "/pos/sales", params={"limit": lim})
        elif act == "lookup":
            if not (code or "").strip():
                return fail("code (barcode or article) is required for action='lookup'")
            wh = _resolve_warehouse(warehouse)
            success, data = _call_eis("GET", "/pos/lookup", params={"warehouse_uuid": wh, "code": code.strip()})
        else:
            return fail("action must be 'sales' or 'lookup'")
        if not success:
            return fail(str(data))
        return ok(pos=data)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def eis_marketplaces(
    view: str = "overview",
    q: str = "",
    marketplace: str = "all",
    status_filter: str = "all",
    barcodes: str = "",
    reserved_only: bool = False,
    limit: int = 25,
) -> str:
    """Inspect WB and Ozon marketplace state via mp-bridge: view='overview'|'stocks'|'orders'|'by-barcodes'."""
    try:
        vw = (view or "overview").strip().lower()
        if vw not in _VALID_MP_VIEWS:
            return fail(f"invalid view '{view}'; expected overview|stocks|orders|by-barcodes")
        mp = (marketplace or "all").strip().lower()
        if mp not in {"all", "wb", "ozon"}:
            return fail("marketplace must be all|wb|ozon")
        lim, err = _parse_int(limit if limit is not None else 25, "limit", minimum=1, maximum=100)
        if err or lim is None:
            return fail(err or "limit must be between 1 and 100")
        params = {
            "view": vw,
            "q": (q or "").strip()[:128],
            "marketplace": mp,
            "status_filter": (status_filter or "all").strip()[:32],
            "barcodes": (barcodes or "").strip()[:1024],
            "reserved_only": str(bool(reserved_only)).lower(),
            "limit": lim,
        }
        success, data = _call_eis("GET", "/marketplaces", params=params)
        if not success:
            return fail(str(data))
        return ok(marketplaces=data)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def eis_search_images(query: str, max_results: int = 6) -> str:
    """Search official brand sites, specialist sport stores, and marketplaces for product photos. Call at most 1-2 times per product."""
    q = (query or "").strip()
    if not q:
        return fail("query is required")
    lim, err = _parse_int(max_results if max_results is not None else 6, "max_results", minimum=1, maximum=12)
    if err or lim is None:
        return fail(err or "max_results must be between 1 and 12")
    collected: list[dict[str, Any]] = []
    providers_used: list[str] = []
    errors: list[str] = []

    tasks: list[tuple[str, Any, str]] = [
        ("yandex", _search_yandex_images, q),
        ("bing_ru", _search_bing_images, q),
        ("bing_official", _search_bing_images, f"{q} официальный сайт"),
    ]
    deadline = time.monotonic() + 22.0
    pool = ThreadPoolExecutor(max_workers=3)
    try:
        futs = [(name, pool.submit(fn, q_arg, lim)) for name, fn, q_arg in tasks]
        for name, fut in futs:
            try:
                batch = fut.result(timeout=max(0.05, deadline - time.monotonic()))
                if batch:
                    providers_used.append(name)
                    collected.extend(batch)
            except Exception as exc:
                errors.append(f"{name}: {type(exc).__name__}")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    ranked = _filter_and_rank_images(q, collected, lim)
    if len(ranked) < lim:
        try:
            ddg_batch = _search_ddg_images(q, lim)
            if ddg_batch:
                providers_used.append("duckduckgo")
                collected.extend(ddg_batch)
                ranked = _filter_and_rank_images(q, collected, lim)
        except Exception as exc:
            errors.append(f"duckduckgo: {type(exc).__name__}")

    if ranked:
        return ok(
            query=q,
            provider="+".join(providers_used) or "none",
            count=len(ranked),
            images=ranked,
            note="Prefer official/store sources over marketplaces; show clean links and stop searching.",
        )
    return ok(
        query=q,
        provider="none",
        count=0,
        images=[],
        note="No matching product photos found; refine once with brand+model or inform the user"
        + (f" ({'; '.join(errors)})" if errors else ""),
    )


@mcp.tool()
def eis_update_product(
    product_id: int,
    site_title: str | None = None,
    site_description: str | None = None,
) -> str:
    """Update a product's site_title and/or site_description in EIS (requires EIS_ALLOW_WRITE=1). Respects MODX template guards."""
    err = _require_write_gate()
    if err:
        return fail(err)
    pid, pid_err = _parse_int(product_id, "product_id", minimum=1)
    if pid_err or pid is None:
        return fail(pid_err or "product_id must be a positive integer")
    if site_title is None and site_description is None:
        return fail("provide site_title and/or site_description")
    payload: dict[str, Any] = {}
    if site_title is not None:
        payload["site_title"] = site_title
    if site_description is not None:
        payload["site_description"] = site_description
    success, data = _call_eis("PATCH", f"/products/{pid}/content", payload=payload)
    if not success:
        return fail(str(data))
    return ok(updated=data)


@mcp.tool()
def eis_moderate_product(
    product_id: int,
    action: str,
    modx_parent_id: int | None = None,
) -> str:
    """Change product moderation state in EIS: action='approve' (publish to hard-pro.ru), 'unpublish', or 'draft' (requires EIS_ALLOW_WRITE=1)."""
    err = _require_write_gate()
    if err:
        return fail(err)
    pid, pid_err = _parse_int(product_id, "product_id", minimum=1)
    if pid_err or pid is None:
        return fail(pid_err or "product_id must be a positive integer")
    act = (action or "").strip().lower()
    if act not in _VALID_MOD_ACTIONS:
        return fail("action must be approve|unpublish|draft")
    payload: dict[str, Any] = {"action": act, "actor": "miyori-agent"}
    if modx_parent_id is not None:
        mpid, mpid_err = _parse_int(modx_parent_id, "modx_parent_id", minimum=0)
        if mpid_err or mpid is None:
            return fail(mpid_err or "modx_parent_id must be a non-negative integer")
        payload["modx_parent_id"] = mpid
    success, data = _call_eis("POST", f"/products/{pid}/moderate", payload=payload)
    if not success:
        return fail(str(data))
    return ok(moderated=data)


_NAT64_NETS = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
)
_CLOUD_METADATA_HOSTS = frozenset({
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
})
_BLOCKED_METADATA_IPS = frozenset({"100.100.100.200", "fd00:ec2::254"})


def _parse_noncanonical_ipv4(host: str):
    """Parse decimal, hex, octal, or shorthand IPv4 literals rejected by ipaddress.ip_address."""
    if not host or ":" in host:
        return None
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    nums: list[int] = []
    for part in parts:
        if not part or not part.isascii():
            return None
        low = part.lower()
        try:
            if low.startswith("0x"):
                if len(low) <= 2 or not all(c in "0123456789abcdef" for c in low[2:]):
                    return None
                val = int(low, 16)
            elif low.startswith("0") and len(low) > 1:
                if not all(c in "01234567" for c in low):
                    return None
                val = int(low, 8)
            else:
                if not low.isdigit():
                    return None
                val = int(low, 10)
        except ValueError:
            return None
        nums.append(val)
    n = len(nums)
    if n == 1:
        if not (0 <= nums[0] <= 0xFFFFFFFF):
            return None
        packed = nums[0]
    elif n == 2:
        if not (0 <= nums[0] <= 0xFF and 0 <= nums[1] <= 0xFFFFFF):
            return None
        packed = (nums[0] << 24) | nums[1]
    elif n == 3:
        if not (0 <= nums[0] <= 0xFF and 0 <= nums[1] <= 0xFF and 0 <= nums[2] <= 0xFFFF):
            return None
        packed = (nums[0] << 24) | (nums[1] << 16) | nums[2]
    else:
        if any(not (0 <= x <= 0xFF) for x in nums):
            return None
        packed = (nums[0] << 24) | (nums[1] << 16) | (nums[2] << 8) | nums[3]
    return ipaddress.IPv4Address(packed)


def _ip_addr_is_public(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if str(addr).lower() in _BLOCKED_METADATA_IPS:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if any(addr in net for net in _NAT64_NETS):
            return False
        if addr.ipv4_mapped is not None:
            return _ip_addr_is_public(addr.ipv4_mapped)
        if addr.sixtofour is not None and not _ip_addr_is_public(addr.sixtofour):
            return False
        if addr.teredo is not None:
            server, client = addr.teredo
            if not (_ip_addr_is_public(server) and _ip_addr_is_public(client)):
                return False
    return bool(
        addr.is_global
        and not (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        )
    )


def _is_public_ip(value: str) -> bool:
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return False
    return _ip_addr_is_public(addr)


def _validate_public_media_url(raw: str) -> tuple[str, str | None]:
    # shortcut: EIS API accepts only a URL string, so EIS backend download must also enforce IP-pinning and redirect validation.
    if not isinstance(raw, str):
        return "", "URL is required"
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw):
        return "", "invalid characters in URL"
    clean = raw.strip(" ")
    if not clean:
        return "", "URL is required"
    if "\\" in clean or any(ord(c) <= 0x20 or ord(c) == 0x7F for c in clean):
        return "", "invalid characters in URL"
    try:
        parts = urlsplit(clean)
        raw_port = parts.port
    except ValueError:
        return "", "invalid URL"
    if parts.scheme.lower() not in ("http", "https"):
        return "", f"URL scheme not allowed: {parts.scheme or '(none)'}"
    if raw_port is not None and not (1 <= raw_port <= 65535):
        return "", f"invalid URL port: {raw_port}"
    port = raw_port if raw_port is not None else (443 if parts.scheme.lower() == "https" else 80)
    if parts.username is not None or parts.password is not None:
        return "", "URL credentials are not allowed"
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        return "", "URL must include a hostname"
    if host in _CLOUD_METADATA_HOSTS or host in _BLOCKED_METADATA_IPS:
        return "", f"non-public destination blocked: {host}"
    try:
        ipaddress.ip_address(host)
        is_literal = True
    except ValueError:
        is_literal = False
    if is_literal:
        if not _is_public_ip(host):
            return "", f"non-public destination blocked: {host}"
        return clean, None
    if _parse_noncanonical_ipv4(host) is not None:
        return "", f"non-canonical IP literal blocked: {host}"
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        return "", f"cannot resolve host {host}: {exc}"
    addresses = [info[4][0] for info in infos]
    if not addresses:
        return "", f"no addresses resolved for {host}"
    for addr in addresses:
        if not _is_public_ip(addr):
            return "", f"destination resolves to non-public address: {host}"
    return clean, None


def _validate_site_gallery_url(raw: str, *, require_public_if_absolute: bool = False):
    if not isinstance(raw, str):
        return "", "site_gallery_url is required"
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw):
        return "", "invalid characters in site_gallery_url"
    clean = raw.strip(" ")
    if not clean:
        return "", "site_gallery_url is required"
    if "\\" in clean or any(ord(c) <= 0x20 or ord(c) == 0x7F for c in clean):
        return "", "invalid characters in site_gallery_url"
    try:
        parts = urlsplit(clean)
    except ValueError:
        return "", "invalid site_gallery_url"
    if parts.scheme:
        if parts.scheme.lower() not in ("http", "https"):
            return "", f"URL scheme not allowed: {parts.scheme}"
        if require_public_if_absolute:
            return _validate_public_media_url(clean)
        return clean, None
    if parts.netloc:
        return "", "protocol-relative site_gallery_url is not allowed"
    return clean, None


@mcp.tool()
def eis_manage_media(
    action: str,
    product_id: int | None = None,
    variant_id: int | None = None,
    image_url: str = "",
    media_id: int | None = None,
    site_gallery_url: str = "",
    clear_site_gallery: bool = False,
    filename: str = "",
    page_url: str = "",
    max_images: int = 10,
    remove_bg: bool = True,
    site_photo_index: int | None = None,
    site_gallery_version: str = "",
) -> str:
    """Manage EIS product photos (requires EIS_ALLOW_WRITE=1): action='attach_url' downloads one public image URL; action='attach_page_gallery' extracts and attaches external page photos; action='import_site_gallery' copies the existing MODX gallery using product_id and the current site_gallery_version, without background removal; action='remove_bg_media' removes background on an existing EIS photo (media_id); action='remove_bg_site' processes a site photo using product_id, zero-based site_photo_index, exact site_gallery_url and site_gallery_version from the current inventory; action='delete_eis_media' deletes an EIS media asset; action='remove_site_gallery' removes one old MODX gallery photo by exact site_gallery_url. Clearing the whole gallery is not allowed."""
    err = _require_write_gate()
    if err:
        return fail(err)
    act = (action or "").strip().lower()
    if act == "attach_url":
        pid, pid_err = _parse_int(product_id, "product_id", minimum=1)
        if pid_err or pid is None:
            return fail(pid_err or "product_id is required for attach_url")
        clean_url, url_err = _validate_public_media_url(image_url)
        if url_err:
            return fail(url_err)
        payload: dict[str, Any] = {
            "url": clean_url,
            "remove_bg": bool(remove_bg),
        }
        if variant_id is not None:
            vid, vid_err = _parse_int(variant_id, "variant_id", minimum=1)
            if vid_err or vid is None:
                return fail(vid_err or "variant_id must be a positive integer")
            payload["variant_id"] = vid
        if filename.strip():
            payload["filename"] = filename.strip()[:120]
        success, data = _call_eis("POST", f"/products/{pid}/media-from-url", payload=payload, timeout=75.0)
    elif act == "attach_page_gallery":
        pid, pid_err = _parse_int(product_id, "product_id", minimum=1)
        if pid_err or pid is None:
            return fail(pid_err or "product_id is required for attach_page_gallery")
        target_page, page_err = _validate_public_media_url(page_url or image_url)
        if page_err:
            return fail(page_err)
        m_img, m_err = _parse_int(max_images if max_images is not None else 10, "max_images", minimum=1)
        if m_err or m_img is None:
            return fail(m_err or "max_images must be a positive integer")
        payload = {
            "page_url": target_page,
            "max_images": max(1, min(m_img, 12)),
            "remove_bg": bool(remove_bg),
        }
        if variant_id is not None:
            vid, vid_err = _parse_int(variant_id, "variant_id", minimum=1)
            if vid_err or vid is None:
                return fail(vid_err or "variant_id must be a positive integer")
            payload["variant_id"] = vid
        success, data = _call_eis("POST", f"/products/{pid}/media-from-page", payload=payload, timeout=150.0)
    elif act == "import_site_gallery":
        pid, pid_err = _parse_int(product_id, "product_id", minimum=1)
        if pid_err or pid is None:
            return fail(pid_err or "product_id is required for import_site_gallery")
        if not isinstance(site_gallery_version, str) or not re.fullmatch(r"[0-9a-f]{64}", site_gallery_version):
            return fail("site_gallery_version must be the current 64-character lowercase hex version from the photo inventory")
        success, data = _call_eis(
            "POST",
            f"/products/{pid}/site-gallery/import",
            payload={"gallery_version": site_gallery_version},
            timeout=150.0,
        )
    elif act == "remove_bg_media":
        mid, mid_err = _parse_int(media_id, "media_id", minimum=1)
        if mid_err or mid is None:
            return fail(mid_err or "media_id is required for remove_bg_media")
        success, data = _call_eis("POST", f"/media/{mid}/remove-bg", timeout=75.0)
    elif act == "remove_bg_site":
        pid, pid_err = _parse_int(product_id, "product_id", minimum=1)
        if pid_err or pid is None:
            return fail(pid_err or "product_id is required for remove_bg_site")
        sidx, sidx_err = _parse_int(site_photo_index, "site_photo_index", minimum=0)
        if sidx_err or sidx is None:
            return fail(sidx_err or "site_photo_index must be non-negative for remove_bg_site")
        clean_site_url, site_err = _validate_site_gallery_url(site_gallery_url, require_public_if_absolute=True)
        if site_err:
            return fail(site_err)
        if not isinstance(site_gallery_version, str) or not re.fullmatch(r"[0-9a-f]{64}", site_gallery_version):
            return fail("site_gallery_version must be the current 64-character lowercase hex version from the photo inventory")
        payload = {"index": sidx, "url": clean_site_url, "gallery_version": site_gallery_version}
        success, data = _call_eis("POST", f"/products/{pid}/site-photo/remove-bg", payload=payload, timeout=75.0)
    elif act == "delete_eis_media":
        mid, mid_err = _parse_int(media_id, "media_id", minimum=1)
        if mid_err or mid is None:
            return fail(mid_err or "media_id is required for delete_eis_media")
        success, data = _call_eis("DELETE", f"/media/{mid}")
    elif act == "remove_site_gallery":
        if clear_site_gallery:
            return fail("Clearing the site gallery is not allowed; remove one explicitly named photo at a time using site_gallery_url")
        pid, pid_err = _parse_int(product_id, "product_id", minimum=1)
        if pid_err or pid is None:
            return fail(pid_err or "product_id is required for remove_site_gallery")
        clean_site_url, site_err = _validate_site_gallery_url(site_gallery_url, require_public_if_absolute=False)
        if site_err:
            return fail(site_err)
        payload = {"clear_all": False, "url": clean_site_url}
        success, data = _call_eis("POST", f"/products/{pid}/site-gallery/remove", payload=payload)
    else:
        return fail("action must be attach_url|attach_page_gallery|import_site_gallery|remove_bg_media|remove_bg_site|delete_eis_media|remove_site_gallery")
    if not success:
        return fail(str(data))
    return ok(media=data)


if __name__ == "__main__":
    # httpx INFO messages include the full selection URL and search terms.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    run_mcp_http(mcp, host=env("MCP_HOST", "127.0.0.1"), port=env_int("EIS_MCP_PORT", 9106))
