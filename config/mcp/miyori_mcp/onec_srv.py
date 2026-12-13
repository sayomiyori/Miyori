"""1C server: production data through the published OData interface.

Read is the default and the only mode that works out of the box. Writes are compiled in
but gated three times: ONEC_ALLOW_WRITE=1, an entity allowlist, and the LibreChat tool
approval policy (mcp:onec:* asks first).

The model never gets to invent an entity name: every call is checked against ONEC_ENTITIES.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.fastmcp import FastMCP

from .common import clip, env, env_flag, env_int, fail, ok

mcp = FastMCP(
    "miyori-onec",
    host=env("MCP_HOST", "0.0.0.0"),
    port=env_int("ONEC_PORT", 9103),
    stateless_http=True,
)

BASE = env("ONEC_BASE").rstrip("/")
USER = env("ONEC_USER")
PASSWORD = env("ONEC_PASSWORD")
TIMEOUT = env_int("ONEC_TIMEOUT", 60)
ALLOW_WRITE = env_flag("ONEC_ALLOW_WRITE", False)
MAX_ROWS = env_int("ONEC_MAX_ROWS", 500)
ALLOWED = {name.strip() for name in env("ONEC_ENTITIES").split(",") if name.strip()}


def _client() -> httpx.Client:
    if not BASE:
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
    if not ALLOWED:
        raise PermissionError(
            "ONEC_ENTITIES is empty; the server refuses every entity until an allowlist is set"
        )
    if entity not in ALLOWED:
        raise PermissionError(
            f"entity {entity!r} is not in ONEC_ENTITIES; allowed: {sorted(ALLOWED)}"
        )
    if not re.fullmatch(r"[A-Za-zА-Яа-я0-9_]+", entity):
        raise ValueError(f"entity name rejected: {entity!r}")
    return entity


@mcp.tool()
def onec_entities() -> str:
    """List the OData entity sets this server exposes to the model."""
    try:
        with _client() as client:
            response = client.get("/$metadata")
            response.raise_for_status()
            xml = response.text
        found = sorted(set(re.findall(r'EntitySet\s+Name="([^"]+)"', xml)))
        visible = [e for e in found if not ALLOWED or e in ALLOWED]
        return ok(
            total=len(found),
            allowed=sorted(ALLOWED) if ALLOWED else "all",
            entities=visible[:400],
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
    """Read rows from one 1C entity set.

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

        with _client() as client:
            response = client.get(f"/{name}", params=params)
            if response.status_code >= 400:
                return fail(
                    f"HTTP {response.status_code}",
                    entity=name,
                    body=clip(response.text, 2000),
                )
            payload = response.json()

        rows = payload.get("value", payload)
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
    """Read one record by its 1C key.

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
    """Create a record. Refused unless ONEC_ALLOW_WRITE=1 on the server.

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
    """Patch fields on an existing record. Refused unless ONEC_ALLOW_WRITE=1.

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
    mcp.run(transport="streamable-http")
