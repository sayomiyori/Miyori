"""Model checks: pass/fail, TTFT and tokens per second.

A test is a fixed request at temperature=0 plus a validator for the answer. The
board's "model tests" panel and `miyori-model test` call the same set, so the
browser and the shell always agree. Long-context checks are marked heavy and are
skipped by "run all": they take minutes and should be started on purpose.

The module knows nothing about the model catalog: it receives a base URL and the
API model name. The board passes `registry.base_for()` and the profile alias.
"""
from __future__ import annotations

import ast
import ipaddress
import json
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

SYSTEM = "You are a local assistant. Answer briefly and to the point."


def _is_local_url(url: str) -> bool:
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback or (addr.is_private and not addr.is_link_local))


# ---------------------------------------------------------------- validators

def _parse_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        raise ValueError("no JSON object found")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("top level is not an object")
    return data


def _code_block(text: str) -> str:
    match = re.search(r"```(?:python|py)?\s*(.*?)```", text or "", re.S)
    if match:
        return match.group(1).strip()
    start = (text or "").find("def add")
    return (text or "")[start:].strip() if start >= 0 else (text or "").strip()


def check_any(text: str, calls: list[dict]) -> tuple[bool, str]:
    return bool((text or "").strip()), ""


def check_lines(text: str, calls: list[dict]) -> tuple[bool, str]:
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    return len(lines) >= 3, f"lines: {len(lines)}"


def check_math(text: str, calls: list[dict]) -> tuple[bool, str]:
    ok = bool(re.search(r"\b391\b", text or ""))
    return ok, "" if ok else f"answer: {(text or '').strip()[:80]}"


def check_json(text: str, calls: list[dict]) -> tuple[bool, str]:
    try:
        data = _parse_json(text)
    except ValueError as exc:
        return False, str(exc)
    city = str(data.get("city", "")).strip().strip('"').lower()
    try:
        pop = float(data.get("population_million"))
    except (TypeError, ValueError):
        pop = None
    ok = city == "berlin" and pop is not None and abs(pop - 3.7) < 0.1
    return ok, f"city={city!r}, population={pop}"


def check_code(text: str, calls: list[dict]) -> tuple[bool, str]:
    code = _code_block(text)
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, f"does not compile: {exc.msg}"
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    return "add" in names, "" if "add" in names else "no def add"


def check_tool(text: str, calls: list[dict]) -> tuple[bool, str]:
    names = [str(c.get("name") or "") for c in calls]
    args = " ".join(str(c.get("arguments") or "") for c in calls)
    ok = "get_weather" in names and "kazan" in args.lower()
    return ok, "" if ok else f"calls: {names or 'none'}, args: {args[:120]}"


def check_ctx(text: str, calls: list[dict]) -> tuple[bool, str]:
    ok = "ORCHID-7731" in (text or "").upper()
    return ok, "" if ok else f"answer: {(text or '').strip()[:60]}"


# ---------------------------------------------------------------- tests

def _ctx_messages(code: str = "ORCHID-7731", words: int = 1200) -> list[dict]:
    phrases = [
        "The warehouse export is refreshed every morning and keeps the snapshot date.",
        "An operator compares the stock figure against the line item and the warehouse.",
        "When the line is missing from the export, the stock figure is unknown.",
        "Reserved units are subtracted from the physical quantity.",
        "The change history helps to notice a mismatch.",
    ]
    body: list[str] = []
    total = 0
    while total < words:
        phrase = phrases[len(body) % len(phrases)]
        body.append(phrase)
        total += len(phrase.split())
    insert_at = max(1, len(body) // 3)
    body.insert(insert_at, f"The verification code for this audit snapshot is {code}.")
    filler = " ".join(body)
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": (
            f"Below is reference text.\n\n{filler}\n\n"
            "A verification code (format WORD-NNNN) is embedded in one sentence of the "
            "reference text above. Return only that code, no explanation."
        )},
    ]


WEATHER_TOOL = [{
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Current weather in a city",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "city name"}},
            "required": ["city"],
        },
    },
}]


@dataclass(frozen=True)
class Test:
    id: str
    title: str
    note: str
    messages: list[dict] | Callable[[], list[dict]]
    check: Callable[[str, list[dict]], tuple[bool, str]]
    max_tokens: int = 160
    tools: list[dict] | None = None
    heavy: bool = False


TESTS: list[Test] = [
    Test("smoke", "Response", "The model answers and streams tokens.",
         [{"role": "user", "content": "Answer with one word: yes."}], check_any, 8),
    Test("ru", "Russian list", "Three capitals, one per line.",
         [{"role": "user", "content": "Перечисли три европейские столицы. "
           "По одной в строке, без нумерации и пояснений."}], check_lines, 80),
    Test("math", "Arithmetic", "17 × 23 = 391, number only.",
         [{"role": "user", "content": "What is 17 times 23? Answer with the number only."}],
         check_math, 16),
    Test("json", "Strict JSON", "Object with city=Berlin and population_million=3.7.",
         [{"role": "system", "content": "Answer with a single JSON object, no markdown, "
           "no explanation."},
          {"role": "user", "content": "Return JSON with city (string, Berlin) and "
           "population_million (number, 3.7)."}], check_json, 120),
    Test("code", "Python code", "Function add(a, b) compiles.",
         [{"role": "user", "content": "Write a Python function add(a, b) that returns "
           "the sum. One code block only."}], check_code, 160),
    Test("tool", "Tool call", "get_weather with the city Kazan.",
         [{"role": "user", "content": "What is the weather in Kazan? Call the "
           "get_weather tool with the right city."}], check_tool, 120, tools=WEATHER_TOOL),
    Test("ctx", "Long context", "Code from a line after ~1 200 words.",
         lambda: _ctx_messages(), check_ctx, 32, heavy=True),
    Test("ctx128", "Context ~70K tokens", "Needle after ~45 000 words - 128K window check.",
         lambda: _ctx_messages(words=45000), check_ctx, 32, heavy=True),
    Test("ctx256", "Context ~245K tokens", "Needle after ~140 000 words - 320K window check.",
         lambda: _ctx_messages(words=140000), check_ctx, 32, heavy=True),
]


def catalog() -> list[dict]:
    return [{"id": t.id, "title": t.title, "note": t.note, "tokens": t.max_tokens,
             "heavy": t.heavy, "tools": bool(t.tools)} for t in TESTS]


# ---------------------------------------------------------------- runner

class _HttpError(Exception):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body


async def stream_events(response: httpx.Response) -> AsyncIterator[dict]:
    """A partial answer must never pass a validator or a benchmark."""
    finished = False
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        if not data:
            continue
        event = json.loads(data)
        if not isinstance(event, dict) or event.get("error") is not None or event.get("type") == "error":
            raise RuntimeError("model stream error")
        choices = event.get("choices", [])
        if not isinstance(choices, list):
            raise RuntimeError("invalid model choices")
        for choice in choices:
            if not isinstance(choice, dict) or choice.get("error") is not None or choice.get("finish_reason") == "error":
                raise RuntimeError("model stream error")
            delta = choice.get("delta") or {}
            if not isinstance(delta, dict) or any(
                not isinstance(delta.get(key) or "", str) for key in ("content", "reasoning_content")
            ):
                raise RuntimeError("invalid model delta")
            if choice.get("finish_reason"):
                finished = True
        yield event
    if not finished:
        raise RuntimeError("incomplete model stream")


async def _post(base: str, body: dict, token: str, timeout: float) -> dict:
    url = f"{base.rstrip('/')}/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    started = time.perf_counter()
    ttft = 0.0
    parts: list[str] = []
    calls: dict[int, dict] = {}
    chunks = 0
    timings: dict[str, Any] = {}
    usage: dict[str, Any] = {}
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(10.0, read=timeout),
        trust_env=not _is_local_url(url),
    ) as cli:
        async with cli.stream("POST", url, json=body, headers=headers) as resp:
            if resp.status_code != 200:
                raw = (await resp.aread())[:400].decode("utf-8", "replace")
                raise _HttpError(resp.status_code, raw)
            async for obj in stream_events(resp):
                if isinstance(obj.get("timings"), dict):
                    timings = obj["timings"]
                if isinstance(obj.get("usage"), dict) and obj["usage"]:
                    usage = obj["usage"]
                for choice in obj.get("choices", []):
                    delta = choice.get("delta") or {}
                    piece = delta.get("content") or ""
                    if piece:
                        if not parts:
                            ttft = (time.perf_counter() - started) * 1000
                        parts.append(piece)
                        chunks += 1
                    for call in delta.get("tool_calls") or []:
                        idx = int(call.get("index") or 0)
                        slot = calls.setdefault(idx, {"name": "", "arguments": ""})
                        fn = call.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]
    elapsed = time.perf_counter() - started
    return {"text": "".join(parts), "calls": [calls[k] for k in sorted(calls)],
            "ttft": ttft or None, "chunks": chunks, "timings": timings,
            "usage": usage, "elapsed": elapsed}


def _gen_tokens(res: dict) -> int:
    usage = res.get("usage") or {}
    try:
        comp = int(usage.get("completion_tokens") or 0)
    except (TypeError, ValueError):
        comp = 0
    if comp > 0:
        return comp
    return int(res.get("chunks") or 0)


def _gen_tps(res: dict) -> float | None:
    timings = res.get("timings") or {}
    try:
        rate = float(timings.get("predicted_per_second") or 0)
    except (TypeError, ValueError):
        rate = 0.0
    if rate > 0:
        return round(rate, 2)
    tokens = _gen_tokens(res)
    elapsed = float(res.get("elapsed") or 0)
    if tokens and elapsed > 0:
        decode_s = elapsed - (float(res.get("ttft") or 0) / 1000)
        denom = decode_s if decode_s > 0 else elapsed
        return round(tokens / denom, 2)
    return None


def _failed(test: Test, exc: Exception, wall: float) -> dict:
    return {"id": test.id, "title": test.title, "ok": False,
            "detail": f"{type(exc).__name__}: {exc}"[:300], "answer": "",
            "ttft_ms": None, "gen_tps": None, "tokens": 0,
            "wall_s": round(wall, 2)}


async def _run_one(base: str, model: str, test: Test, token: str,
                   timeout: float) -> dict:
    msgs = test.messages() if callable(test.messages) else test.messages
    body: dict[str, Any] = {
        "model": model,
        "messages": msgs,
        "max_tokens": test.max_tokens,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if test.tools:
        body["tools"] = test.tools
    started = time.perf_counter()
    try:
        try:
            res = await _post(base, body, token, timeout)
        except _HttpError as exc:
            # Older chat templates or servers without stream_options: retry plain.
            if exc.status != 400:
                raise
            body.pop("chat_template_kwargs", None)
            body.pop("stream_options", None)
            res = await _post(base, body, token, timeout)
    except Exception as exc:  # noqa: BLE001 - one broken test must not kill the panel
        return _failed(test, exc, time.perf_counter() - started)
    text = (res["text"] or "").strip()
    try:
        ok, detail = test.check(text, res["calls"])
    except Exception as exc:  # noqa: BLE001 - a broken answer fails only this test
        ok, detail = False, f"validator: {type(exc).__name__}: {exc}"[:200]
    return {"id": test.id, "title": test.title, "ok": bool(ok),
            "detail": "" if ok else str(detail)[:300], "answer": text[:1200],
            "ttft_ms": round(res["ttft"], 1) if res.get("ttft") else None,
            "gen_tps": _gen_tps(res), "tokens": _gen_tokens(res),
            "wall_s": round(res["elapsed"], 2)}


async def run(base: str, model: str, ids: list[str] | None = None,
              token: str = "", timeout: float = 600.0) -> dict:
    """Run the tests one after another: there is one slot, parallel calls only hurt."""
    chosen = [t for t in TESTS if t.id in ids] if ids else [t for t in TESTS if not t.heavy]
    started = time.perf_counter()
    results = [await _run_one(base, model, test, token, timeout) for test in chosen]
    passed = sum(1 for r in results if r["ok"])
    return {"model": model, "base": base, "results": results,
            "summary": {"passed": passed, "total": len(results),
                        "wall_s": round(time.perf_counter() - started, 2)}}
