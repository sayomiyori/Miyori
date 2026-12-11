#!/usr/bin/env python3
"""Scenario C, browser side: how much does LibreChat's UI add on top of the agent?

The tap (tap.py) already measures the agent leg for the very same request. This
script measures the human-visible leg: send -> first rendered token -> completion.
The difference is the UI cost.

First run needs a login:

    python ui_bench.py --login          # headed browser, log in, press Enter
    python ui_bench.py --runs 3 --json ui.json --tap-log tap.jsonl

Selectors differ between LibreChat releases. They live in selectors.json
(copy selectors.example.json); the script fails loudly instead of guessing.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
AUTH = HERE / "auth.json"
SELECTORS = HERE / "selectors.json"


def load_selectors() -> dict[str, str]:
    path = SELECTORS if SELECTORS.is_file() else HERE / "selectors.example.json"
    if not path.is_file():
        sys.exit("selectors.json is missing (copy selectors.example.json)")
    return json.loads(path.read_text(encoding="utf-8"))


def last_tap(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for line in reversed(lines):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("stream") and record.get("ttft_ms") is not None:
            return record
    return None


def measure(page, prompt: str, sel: dict[str, str], settle: float) -> dict[str, Any]:
    composer = page.locator(sel["composer"]).first
    composer.wait_for(state="visible", timeout=30000)
    before = len(page.locator(sel["messages"]).all())

    composer.click()
    composer.fill(prompt)
    sent = time.perf_counter()
    composer.press("Enter")

    # first rendered token
    ttft = None
    deadline = sent + 300
    while time.perf_counter() < deadline:
        msgs = page.locator(sel["messages"]).all()
        if len(msgs) > before:
            text = msgs[-1].inner_text().strip()
            if text:
                ttft = (time.perf_counter() - sent) * 1000
                break
        page.wait_for_timeout(50)
    if ttft is None:
        return {"ok": False, "error": "no rendered answer within 300 s"}

    # completion: text stops growing
    last_len = -1
    stable_since = time.perf_counter()
    while time.perf_counter() < sent + 900:
        msgs = page.locator(sel["messages"]).all()
        text = msgs[-1].inner_text().strip() if msgs else ""
        if len(text) != last_len:
            last_len = len(text)
            stable_since = time.perf_counter()
        elif (time.perf_counter() - stable_since) >= settle:
            break
        page.wait_for_timeout(100)

    total = (time.perf_counter() - sent) * 1000
    return {"ok": True, "ttft_ms": round(ttft, 1), "total_ms": round(total, 1),
            "chars": last_len}


def main() -> int:
    parser = argparse.ArgumentParser(description="LibreChat UI timing for scenario C")
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--prompt", default=(
        "Write a Python function that merges two sorted lists into one sorted list. "
        "Return the code only, with a short docstring."))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--tap-log", default="tap.jsonl")
    parser.add_argument("--settle", type=float, default=1.5)
    parser.add_argument("--json", help="write the report here")
    parser.add_argument("--login", action="store_true", help="open a browser to log in once")
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("playwright is required: pip install playwright && playwright install chromium")

    sel = load_selectors()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not (args.headed or args.login))
        context = browser.new_context(storage_state=str(AUTH) if AUTH.is_file() else None)
        page = context.new_page()
        try:
            page.goto(args.url, wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001 - unreachable UI is a setup problem, not a bug
            browser.close()
            sys.exit(f"LibreChat is not reachable at {args.url}: {type(exc).__name__}")

        if args.login:
            print("Log in in the opened window, then press Enter here.")
            input()
            context.storage_state(path=str(AUTH))
            print(f"session saved to {AUTH}")
            browser.close()
            return 0

        if sel.get("model_label"):
            try:
                page.get_by_text(sel["model_label"], exact=False).first.click(timeout=5000)
            except Exception:  # noqa: BLE001 - model picker is optional for a single endpoint
                pass

        samples = []
        for index in range(args.runs):
            result = measure(page, args.prompt, sel, args.settle)
            tap = last_tap(Path(args.tap_log))
            if result.get("ok") and tap:
                result["tap_ttft_ms"] = tap.get("ttft_ms")
                result["tap_total_ms"] = tap.get("total_ms")
                result["ui_ttft_overhead_ms"] = round(
                    result["ttft_ms"] - float(tap.get("ttft_ms") or 0), 1)
                result["ui_total_overhead_ms"] = round(
                    result["total_ms"] - float(tap.get("total_ms") or 0), 1)
            samples.append(result)
            print(f"run {index + 1}/{args.runs}: {result}")
            page.wait_for_timeout(1000)

        browser.close()

    good = [s for s in samples if s.get("ok")]
    report = {"runs": args.runs, "samples": samples,
              "median_ttft_ms": sorted(s["ttft_ms"] for s in good)[len(good) // 2] if good else None,
              "median_total_ms": sorted(s["total_ms"] for s in good)[len(good) // 2] if good else None}
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"report -> {args.json}")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
