#!/usr/bin/env python3
"""Latency bench for the two topologies.

Measures, over the streaming HTTP surface every OpenAI-compatible endpoint exposes:
  - TTFT            time from request sent to first content token
  - decode rate     tokens per second after the first token
  - total           wall time for the whole turn
  - tool calls      how many tool_call deltas the endpoint emitted

What this can and cannot see:
  local-baseline  the model with nothing in front of it. This is the number to beat.
  openclaw        topology B; the agent loop is inside the measured call.
  topology A      not reachable over a documented HTTP surface. Its model latency is
                  the baseline, and its tool behaviour is judged in the UI with
                  bench/scorecard.md.

Usage:
  python bench/bench.py                       # every target, every prompt
  python bench/bench.py --target openclaw
  python bench/bench.py --runs 5 --max-tokens 1024
  python bench/bench.py --json out.json

Environment:
  Keys are read by name from targets.json -> api_key_env, out of the process env.
  A missing key is a hard error, not a skipped target.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

try:
    import httpx
except ImportError:
    sys.exit("httpx is required: python -m pip install httpx")

ROOT = Path(__file__).resolve().parent


def load(name: str) -> dict[str, Any]:
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def stream_once(
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    max_tokens: int,
    timeout: float,
) -> dict[str, Any]:
    payload = {
        "model": model,
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "messages": [{"role": "user", "content": prompt}],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }

    started = time.perf_counter()
    first_token: float | None = None
    tokens = 0
    tool_calls = 0
    error: str | None = None

    try:
        with httpx.Client(timeout=timeout) as client:
            with client.stream(
                "POST", f"{base_url}/chat/completions", json=payload, headers=headers
            ) as response:
                if response.status_code >= 400:
                    body = b"".join(response.iter_bytes()).decode("utf-8", "replace")
                    return {
                        "ok": False,
                        "error": f"HTTP {response.status_code}: {body[:300]}",
                    }
                for line in response.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("tool_calls"):
                            tool_calls += len(delta["tool_calls"])
                        if delta.get("content"):
                            tokens += 1
                            if first_token is None:
                                first_token = time.perf_counter()
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"

    finished = time.perf_counter()
    if error:
        return {"ok": False, "error": error}
    if first_token is None:
        return {"ok": False, "error": "no content tokens received"}

    decode_span = finished - first_token
    return {
        "ok": True,
        "ttft_ms": round((first_token - started) * 1000, 1),
        "total_ms": round((finished - started) * 1000, 1),
        "tokens": tokens,
        "tok_per_s": round(tokens / decode_span, 1) if decode_span > 0 else None,
        "tool_calls": tool_calls,
    }


def p50(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def main() -> int:
    parser = argparse.ArgumentParser(description="Miyori rig latency bench")
    parser.add_argument("--target", action="append", help="repeatable; default: all")
    parser.add_argument("--prompt-id", action="append", help="repeatable; default: latency ones")
    parser.add_argument("--runs", type=int, default=0, help="override targets.json runs")
    parser.add_argument("--max-tokens", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--json", help="write the full report here")
    args = parser.parse_args()

    targets_cfg = load("targets.json")
    prompts = load("prompts.json")["prompts"]
    runs = args.runs or int(targets_cfg.get("runs", 3))
    max_tokens = args.max_tokens or int(targets_cfg.get("max_tokens", 512))

    want_targets = args.target or list(targets_cfg["targets"])
    missing = [t for t in want_targets if t not in targets_cfg["targets"]]
    if missing:
        print(f"unknown target(s): {missing}")
        return 2

    if args.prompt_id:
        chosen = [p for p in prompts if p["id"] in args.prompt_id]
    else:
        chosen = [p for p in prompts if p["kind"] == "latency"]
    if not chosen:
        print("no prompts selected")
        return 2

    report: dict[str, Any] = {"runs": runs, "max_tokens": max_tokens, "results": {}}

    for name in want_targets:
        cfg = targets_cfg["targets"][name]
        key = os.environ.get(cfg["api_key_env"], "")
        if not key:
            print(f"[{name}] missing env {cfg['api_key_env']} - refusing to measure blind")
            report["results"][name] = {"ok": False, "error": "missing api key"}
            continue

        per_prompt: list[dict[str, Any]] = []
        for prompt in chosen:
            samples = []
            for index in range(runs):
                result = stream_once(
                    cfg["base_url"], key, cfg["model"], prompt["prompt"], max_tokens, args.timeout
                )
                result["run"] = index + 1
                samples.append(result)
                print(
                    f"[{name}] {prompt['id']} run {index + 1}: "
                    f"ttft={result.get('ttft_ms')} ms "
                    f"tok/s={result.get('tok_per_s')} "
                    f"tools={result.get('tool_calls')}"
                    + (f" ERROR {result.get('error')}" if not result.get("ok") else "")
                )
            good = [s for s in samples if s.get("ok")]
            per_prompt.append(
                {
                    "id": prompt["id"],
                    "samples": samples,
                    "p50_ttft_ms": p50([s["ttft_ms"] for s in good]),
                    "p50_tok_per_s": p50([s["tok_per_s"] for s in good if s.get("tok_per_s")]),
                    "p50_total_ms": p50([s["total_ms"] for s in good]),
                    "tool_calls": sum(s.get("tool_calls") or 0 for s in samples),
                }
            )
        report["results"][name] = {"ok": True, "prompts": per_prompt}

    print()
    header = f"{'target':<16}{'prompt':<14}{'ttft p50':>10}{'tok/s p50':>11}{'total p50':>11}"
    print(header)
    print("-" * len(header))
    for name, block in report["results"].items():
        if not block.get("ok"):
            print(f"{name:<16}{'-':<14}{'failed':>10}")
            continue
        for prompt in block["prompts"]:
            print(
                f"{name:<16}{prompt['id']:<14}"
                f"{str(prompt['p50_ttft_ms']):>10}"
                f"{str(prompt['p50_tok_per_s']):>11}"
                f"{str(prompt['p50_total_ms']):>11}"
            )

    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nreport -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
