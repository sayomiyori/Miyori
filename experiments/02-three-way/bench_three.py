#!/usr/bin/env python3
"""Three-way latency bench: raw model vs Miyori agent vs agent through LibreChat.

Scenarios
  raw        the engine directly            (model throughput)
  agent      Miyori agent loop              (loop cost)
  tap        LibreChat -> tap -> agent      (agent leg of scenario C)

Every scenario is measured over the same OpenAI-compatible streaming surface, with
the same prompt, temperature, max_tokens and thinking off. Nothing here mutates
state: it only sends chat completions and reads usage from the stream.

Usage
  python bench_three.py --check
  MIYORI_PASS=... python bench_three.py --scenario raw --scenario agent --runs 3 --json out.json

Configuration comes from targets.json next to this file (see targets.example.json),
and keys are read from the environment by NAME. A missing key is a hard error.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

try:
    import httpx
except ImportError:
    sys.exit("httpx is required: python -m pip install httpx")

HERE = Path(__file__).resolve().parent
THINKING_OFF = {"enable_thinking": False}


# ---------------------------------------------------------------- target config

def load_targets() -> dict[str, dict[str, Any]]:
    for name in ("targets.json", "targets.example.json"):
        path = HERE / name
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            targets = dict(data["targets"])
            # _prompt lives next to "targets", not inside a target; hoist it so
            # --prompt has a file-based fallback and the report can record it.
            if data.get("_prompt"):
                targets["_prompt"] = data["_prompt"]
            return targets
    sys.exit("targets.json is missing (copy targets.example.json and fill it)")


def api_key(target: dict[str, Any]) -> str:
    env_name = target.get("api_key_env")
    if not env_name:
        return ""
    return os.environ.get(env_name, "")


# ---------------------------------------------------------------- vram sampling

class VramSampler:
    """Peak GPU memory while a request runs. Silent no-op without nvidia-smi."""

    def __init__(self, index: int = 0, interval: float = 0.5) -> None:
        self.index = index
        self.interval = interval
        self.peak: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _read(self) -> int | None:
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits",
                 "-i", str(self.index)],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip()
            return int(out.splitlines()[0]) if out else None
        except (OSError, ValueError, subprocess.SubprocessError, IndexError):
            return None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            value = self._read()
            if value is not None:
                self.peak = value if self.peak is None else max(self.peak, value)

    def __enter__(self) -> "VramSampler":
        self.peak = self._read()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)


# ---------------------------------------------------------------- one request

def stream_once(target: dict[str, Any], prompt: str, max_tokens: int,
                timeout: float) -> dict[str, Any]:
    base = str(target["base_url"]).rstrip("/")
    key = api_key(target)
    if target.get("api_key_env") and not key:
        return {"ok": False, "error": f"missing env {target['api_key_env']}"}

    payload = {
        "model": target["model"],
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "messages": [{"role": "user", "content": prompt}],
        "chat_template_kwargs": THINKING_OFF,
    }
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    started = time.perf_counter()
    first: float | None = None
    tokens = 0
    chunks = 0
    usage: dict[str, Any] = {}
    timings: dict[str, Any] = {}
    finish: str | None = None

    try:
        with httpx.Client(timeout=httpx.Timeout(30.0, read=timeout)) as client:
            with client.stream("POST", f"{base}/chat/completions",
                               json=payload, headers=headers) as resp:
                if resp.status_code != 200:
                    body = (resp.read() or b"")[:300].decode("utf-8", "replace")
                    return {"ok": False, "error": f"HTTP {resp.status_code}: {body}"}
                for line in resp.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except ValueError:
                        continue
                    if isinstance(obj.get("usage"), dict):
                        usage = obj["usage"]
                    if isinstance(obj.get("timings"), dict):
                        timings = obj["timings"]
                    for choice in obj.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            tokens += 1
                            chunks += 1
                            if first is None:
                                first = time.perf_counter()
                        if choice.get("finish_reason"):
                            finish = choice["finish_reason"]
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    finished = time.perf_counter()
    if first is None:
        return {"ok": False, "error": "no content tokens"}

    ttft = first - started
    decode_span = finished - first
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens") or tokens

    prefill_tps = timings.get("prompt_per_second")
    prefill_estimated = False
    if not prefill_tps and prompt_tokens and ttft > 0:
        prefill_tps = prompt_tokens / ttft
        prefill_estimated = True

    decode_tps = timings.get("predicted_per_second")
    if not decode_tps and completion_tokens and decode_span > 0:
        decode_tps = completion_tokens / decode_span

    return {
        "ok": True,
        "ttft_ms": round(ttft * 1000, 1),
        "total_ms": round((finished - started) * 1000, 1),
        "decode_tps": round(float(decode_tps), 2) if decode_tps else None,
        "prefill_tps": round(float(prefill_tps), 1) if prefill_tps else None,
        "prefill_estimated": prefill_estimated,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "chunks": chunks,
        "finish_reason": finish,
    }


# ---------------------------------------------------------------- aggregation

def p(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return round(ordered[idx], 1)


def median(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def summarise(samples: list[dict[str, Any]]) -> dict[str, Any]:
    good = [s for s in samples if s.get("ok")]
    if not good:
        return {"ok": False, "errors": [s.get("error") for s in samples if s.get("error")][:3]}
    ttft = [s["ttft_ms"] for s in good]
    total = [s["total_ms"] for s in good]
    decode = [s["decode_tps"] for s in good if s.get("decode_tps")]
    prefill = [s["prefill_tps"] for s in good if s.get("prefill_tps")]
    return {
        "ok": True,
        "runs": len(good),
        "ttft_median": median(ttft), "ttft_p95": p(ttft, 0.95),
        "total_median": median(total),
        "decode_median": median(decode), "decode_p95": p(decode, 0.95),
        "prefill_median": median(prefill),
        "prompt_tokens": good[0].get("prompt_tokens"),
        "completion_tokens": median([s["completion_tokens"] for s in good]),
        "vram_peak_mib": max((s.get("vram_peak_mib") or 0 for s in good), default=None),
    }


def overhead(base: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    if not (base.get("ok") and other.get("ok")):
        return {"ok": False}
    def delta(key: str) -> float | None:
        a, b = base.get(key), other.get(key)
        if a in (None, 0) or b is None:
            return None
        return round(float(b) - float(a), 1)
    def pct(key: str) -> float | None:
        a, b = base.get(key), other.get(key)
        if a in (None, 0) or b is None:
            return None
        return round((float(b) - float(a)) / float(a) * 100, 1)
    return {
        "ok": True,
        "ttft_delta_ms": delta("ttft_median"), "ttft_pct": pct("ttft_median"),
        "decode_delta_tps": delta("decode_median"), "decode_pct": pct("decode_median"),
    }


# ---------------------------------------------------------------- main

def prompt_for(mode: str, index: int, base_prompt: str) -> str:
    """cold: unique prefix defeats the prefix cache. warm: byte-identical prompt."""
    if mode == "warm":
        return base_prompt
    return f"[run {uuid.uuid4().hex[:8]}] {base_prompt}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Miyori 0.2 three-way bench")
    parser.add_argument("--scenario", action="append",
                        choices=["raw", "agent", "tap"], help="repeatable")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--mode", choices=["cold", "warm"], default="warm")
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--gpu", type=int, default=0)
    parser.add_argument("--json", help="write the report here")
    parser.add_argument("--prompt", help="override targets._prompt; use the same string for ui_bench.py")
    parser.add_argument("--check", action="store_true", help="only verify targets answer /v1/models")
    args = parser.parse_args()

    targets = load_targets()
    wanted = args.scenario or ["raw", "agent"]

    if args.check:
        for name in wanted:
            target = targets.get(name)
            if not target:
                print(f"{name:<10} not configured")
                continue
            base = str(target["base_url"]).rstrip("/")
            headers = {}
            key = api_key(target)
            if key:
                headers["Authorization"] = f"Bearer {key}"
            try:
                with httpx.Client(timeout=10) as client:
                    resp = client.get(f"{base}/models", headers=headers)
                print(f"{name:<10} HTTP {resp.status_code}  {base}")
            except Exception as exc:  # noqa: BLE001
                print(f"{name:<10} unreachable: {type(exc).__name__}: {exc}")
        return 0

    prompt = args.prompt or targets.get("_prompt") or (
        "Write a Python function that merges two sorted lists into one sorted list. "
        "Return the code only, with a short docstring."
    )
    report: dict[str, Any] = {"mode": args.mode, "runs": args.runs,
                              "max_tokens": args.max_tokens, "prompt": prompt,
                              "scenarios": {}}

    for name in wanted:
        target = targets.get(name)
        if not target:
            print(f"[{name}] not configured, skipped")
            continue
        samples = []
        for index in range(args.runs):
            text = prompt_for(args.mode, index, prompt)
            with VramSampler(index=args.gpu) as vram:
                result = stream_once(target, text, args.max_tokens, args.timeout)
            result["vram_peak_mib"] = vram.peak
            samples.append(result)
            print(f"[{name}] run {index + 1}/{args.runs}: "
                  f"ttft={result.get('ttft_ms')} ms decode={result.get('decode_tps')} tok/s"
                  + (f" ERROR {result.get('error')}" if not result.get("ok") else ""))
        report["scenarios"][name] = {"summary": summarise(samples), "samples": samples}

    if "raw" in report["scenarios"] and "agent" in report["scenarios"]:
        report["overhead_agent"] = overhead(report["scenarios"]["raw"]["summary"],
                                            report["scenarios"]["agent"]["summary"])
    if "agent" in report["scenarios"] and "tap" in report["scenarios"]:
        report["overhead_tap"] = overhead(report["scenarios"]["agent"]["summary"],
                                                report["scenarios"]["tap"]["summary"])

    header = f"{'scenario':<12}{'ttft med':>10}{'ttft p95':>10}{'decode':>10}{'total':>10}{'vram':>8}"
    print()
    print(header)
    print("-" * len(header))
    for name, block in report["scenarios"].items():
        s = block["summary"]
        if not s.get("ok"):
            print(f"{name:<12}{'FAILED':>10}")
            continue
        print(f"{name:<12}{s['ttft_median']:>10}{s['ttft_p95']:>10}"
              f"{str(s['decode_median']):>10}{s['total_median']:>10}"
              f"{str(s['vram_peak_mib']):>8}")
    for key in ("overhead_agent", "overhead_tap"):
        if report.get(key, {}).get("ok"):
            o = report[key]
            print(f"{key}: ttft {o['ttft_delta_ms']} ms ({o['ttft_pct']}%), "
                  f"decode {o['decode_delta_tps']} tok/s ({o['decode_pct']}%)")

    if args.json:
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nreport -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
