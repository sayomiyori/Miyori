#!/usr/bin/env python3
"""Benchmark CLI emitting dated median + p95 latency/throughput reports (T-4.2).

Examples:
  python bin/miyori-bench.py --mode raw --runs 5 --warmup 1
  python bin/miyori-bench.py --mode all --baseline benchmarks/reports/prev.json --fail-regression-pct 5
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parent.parent
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_vars(
    value: str,
    extra_env: dict[str, str] | None = None,
    *,
    max_hops: int = 4,
) -> tuple[str, bool]:
    missing = False

    def _sub(match: re.Match[str]) -> str:
        nonlocal missing
        key = match.group(1)
        if extra_env and key in extra_env and extra_env[key]:
            return str(extra_env[key])
        val = os.environ.get(key, "")
        if not val:
            missing = True
        return val

    cur = value
    for _ in range(max(1, max_hops)):
        nxt = _VAR_RE.sub(_sub, cur)
        if nxt == cur or not _VAR_RE.search(nxt):
            cur = nxt
            break
        cur = nxt
    return cur, missing


def is_local_url(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * max(0.0, min(100.0, float(p))) / 100.0
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def summarize_samples(samples: list[dict[str, float]]) -> dict[str, Any]:
    if not samples:
        return {"count": 0, "metrics": {}}
    keys = sorted({k for row in samples for k in row})
    metrics: dict[str, dict[str, float]] = {}
    for key in keys:
        vals = [float(row[key]) for row in samples if key in row]
        if not vals:
            continue
        metrics[key] = {
            "median": round(percentile(vals, 50.0), 2),
            "p95": round(percentile(vals, 95.0), 2),
            "min": round(min(vals), 2),
            "max": round(max(vals), 2),
        }
    return {"count": len(samples), "metrics": metrics}


def compare_baseline(
    current: dict[str, Any],
    baseline: dict[str, Any],
    threshold_pct: float = 0.0,
) -> list[dict[str, Any]]:
    """Compare current mode summaries against baseline; return entries exceeding threshold_pct."""
    regressions: list[dict[str, Any]] = []
    cur_modes = current.get("results") or {}
    base_modes = baseline.get("results") or {}
    for mode, cur_summary in cur_modes.items():
        base_summary = base_modes.get(mode) or {}
        cur_metrics = cur_summary.get("metrics") or {}
        base_metrics = base_summary.get("metrics") or {}
        for metric, cur_stats in cur_metrics.items():
            base_stats = base_metrics.get(metric)
            if not isinstance(base_stats, dict):
                continue
            cur_med = float(cur_stats.get("median") or 0.0)
            base_med = float(base_stats.get("median") or 0.0)
            if base_med <= 0.0:
                continue
            if metric == "decode_tok_s":
                # Lower decode tok/s is a throughput regression.
                delta_pct = ((base_med - cur_med) / base_med) * 100.0
            else:
                delta_pct = ((cur_med - base_med) / base_med) * 100.0
            if delta_pct > float(threshold_pct):
                regressions.append({
                    "mode": mode,
                    "metric": metric,
                    "baseline_median": base_med,
                    "current_median": cur_med,
                    "regression_pct": round(delta_pct, 2),
                    "threshold_pct": float(threshold_pct),
                })
    return regressions


def _resolve_model_name(cli: httpx.Client, model_url: str, explicit: str) -> str:
    if explicit.strip():
        return explicit.strip()
    try:
        r = cli.get(f"{model_url.rstrip('/')}/v1/models", timeout=5.0)
        if r.status_code == 200:
            data = r.json().get("data") or []
            if data and isinstance(data[0], dict) and data[0].get("id"):
                return str(data[0]["id"])
    except (httpx.HTTPError, ValueError):
        pass
    return os.environ.get("MIYORI_MODEL_NAME", "local-model")


def _agent_chat_url(agent_url: str) -> str:
    clean = agent_url.rstrip("/")
    parsed = urlsplit(clean)
    if clean.endswith("/agent") or parsed.port == 8775:
        return f"{clean}/agent/api/chat" if not clean.endswith("/agent") else f"{clean}/api/chat"
    return f"{clean}/api/chat"


def _discover_mcp_target(explicit: str, extra_auth: str = "") -> tuple[str, dict[str, str]]:
    hdrs: dict[str, str] = {}
    if extra_auth.strip():
        hdrs["Authorization"] = extra_auth.strip()
    if explicit.strip():
        return explicit.strip(), hdrs

    missing_detail = ""
    for candidate in (ROOT / "agent" / "mcp.json", ROOT / "config" / "mcp" / "servers.json"):
        if not candidate.is_file():
            continue
        try:
            cfg = json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        for srv_name, spec in (cfg.get("servers") or {}).items():
            if not isinstance(spec, dict) or spec.get("disabled") or not spec.get("url"):
                continue
            raw_env = {str(k): str(v) for k, v in (spec.get("env") or {}).items()}
            env_map: dict[str, str] = {}
            for ek, ev in raw_env.items():
                other_env = {ok: ov for ok, ov in raw_env.items() if ok != ek}
                expanded_ev, _ = _expand_vars(ev, other_env)
                env_map[ek] = expanded_ev
            missing_var = False
            url, url_miss = _expand_vars(str(spec["url"]), env_map)
            url = url.strip()
            if url_miss or not url:
                missing_var = True
            has_cli_auth = bool(hdrs.get("Authorization"))
            srv_hdrs: dict[str, str] = {}
            for k, v in (spec.get("headers") or {}).items():
                if has_cli_auth and str(k).lower() == "authorization":
                    continue
                expanded, miss = _expand_vars(str(v), env_map)
                clean = expanded.strip()
                if miss:
                    missing_var = True
                if clean and clean.lower() != "bearer":
                    srv_hdrs[str(k)] = clean
            if spec.get("auth") and not has_cli_auth and not any(k.lower() == "authorization" for k in srv_hdrs):
                expanded_auth, miss = _expand_vars(str(spec["auth"]), env_map)
                clean_auth = expanded_auth.strip()
                if miss:
                    missing_var = True
                if clean_auth and clean_auth.lower() != "bearer":
                    srv_hdrs["Authorization"] = clean_auth
            srv_hdrs.update(hdrs)
            if not missing_var:
                return url, srv_hdrs
            if not missing_detail:
                missing_detail = f"MCP server {srv_name!r} ({url}) references unset ${{VAR}} environment placeholder(s)"
    if missing_detail:
        raise RuntimeError(missing_detail)
    return "", hdrs


def _bench_raw_once(
    cli: httpx.Client,
    model_url: str,
    model_name: str,
    prompt: str,
    max_tokens: int,
) -> dict[str, float]:
    url = f"{model_url.rstrip('/')}/v1/chat/completions"
    body = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": 0.6,
        "chat_template_kwargs": {"enable_thinking": False},
        "stream_options": {"include_usage": True},
    }
    t0 = time.perf_counter()
    first_tok_t: float | None = None
    chunks_chars = 0
    comp_tokens = 0
    with cli.stream("POST", url, json=body, timeout=httpx.Timeout(10.0, read=120.0)) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"raw model HTTP {resp.status_code}")
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                ev = json.loads(data)
            except ValueError:
                continue
            usage = ev.get("usage")
            if isinstance(usage, dict) and usage.get("completion_tokens"):
                comp_tokens = int(usage["completion_tokens"])
            for ch in ev.get("choices") or []:
                delta = ch.get("delta") or {}
                txt = delta.get("content") or delta.get("reasoning_content") or ""
                if txt:
                    if first_tok_t is None:
                        first_tok_t = time.perf_counter()
                    chunks_chars += len(txt)
    t_end = time.perf_counter()
    if first_tok_t is None:
        first_tok_t = t_end
    ttft_ms = (first_tok_t - t0) * 1000.0
    total_ms = (t_end - t0) * 1000.0
    decode_s = max(0.001, t_end - first_tok_t)
    eff_toks = comp_tokens if comp_tokens > 0 else max(1, round(chunks_chars / 3.8))
    return {
        "ttft_ms": round(ttft_ms, 2),
        "total_ms": round(total_ms, 2),
        "decode_tok_s": round(eff_toks / decode_s, 2),
    }


def _bench_agent_once(
    cli: httpx.Client,
    agent_url: str,
    model_name: str,
    prompt: str,
    user: str,
    password: str,
) -> dict[str, float]:
    url = _agent_chat_url(agent_url)
    headers = {"X-Miyori-Request": "1"}
    auth = (user, password) if password else None
    body: dict[str, Any] = {"text": prompt, "ephemeral": True, "thinking": False}
    if model_name:
        body["model"] = model_name
    t0 = time.perf_counter()
    first_tok_t: float | None = None
    chunks_chars = 0
    done_tok_s = 0.0
    with cli.stream("POST", url, json=body, headers=headers, auth=auth, timeout=httpx.Timeout(10.0, read=120.0)) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"agent HTTP {resp.status_code}")
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            try:
                ev = json.loads(line[5:].strip())
            except ValueError:
                continue
            kind = ev.get("type")
            if kind in ("assistant", "reasoning") and ev.get("text"):
                if first_tok_t is None:
                    first_tok_t = time.perf_counter()
                chunks_chars += len(str(ev["text"]))
            elif kind == "done":
                if isinstance(ev.get("tok_s"), (int, float)):
                    done_tok_s = float(ev["tok_s"])
            elif kind == "error":
                raise RuntimeError(f"agent SSE error: {ev.get('text')}")
            elif kind == "eof":
                break
    t_end = time.perf_counter()
    if first_tok_t is None:
        first_tok_t = t_end
    ttft_ms = (first_tok_t - t0) * 1000.0
    total_ms = (t_end - t0) * 1000.0
    decode_s = max(0.001, t_end - first_tok_t)
    tok_s = done_tok_s if done_tok_s > 0 else (max(1, round(chunks_chars / 3.8)) / decode_s)
    return {
        "ttft_ms": round(ttft_ms, 2),
        "total_ms": round(total_ms, 2),
        "decode_tok_s": round(tok_s, 2),
    }


def _parse_mcp_sse(text: str, rid: int | None) -> dict[str, Any]:
    buf: list[str] = []
    last_msg: dict[str, Any] | None = None
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if not line:
            if buf:
                payload = "\n".join(buf)
                buf.clear()
                try:
                    msg = json.loads(payload)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    last_msg = msg
                    if rid is None or msg.get("id") == rid:
                        if "error" in msg:
                            raise RuntimeError(f"MCP RPC error: {msg['error']}")
                        return msg.get("result") or {}
            continue
        if line.startswith("data:"):
            buf.append(line[5:].lstrip())
    if buf:
        try:
            msg = json.loads("\n".join(buf))
            if isinstance(msg, dict):
                last_msg = msg
                if rid is None or msg.get("id") == rid:
                    if "error" in msg:
                        raise RuntimeError(f"MCP RPC error: {msg['error']}")
                    return msg.get("result") or {}
        except ValueError:
            pass
    if last_msg and "error" in last_msg:
        raise RuntimeError(f"MCP RPC error: {last_msg['error']}")
    raise RuntimeError("MCP SSE response contained no matching JSON-RPC result")


def _mcp_post(
    cli: httpx.Client,
    url: str,
    payload: dict[str, Any],
    session_id: str,
    extra_headers: dict[str, str] | None = None,
) -> tuple[str, dict[str, Any]]:
    hdrs = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2025-06-18",
        **(extra_headers or {}),
    }
    if session_id:
        hdrs["Mcp-Session-Id"] = session_id
    resp = cli.post(url, json=payload, headers=hdrs, timeout=15.0)
    if resp.status_code >= 400:
        raise RuntimeError(f"MCP HTTP {resp.status_code}")
    new_sid = resp.headers.get("mcp-session-id") or session_id
    if "id" not in payload or resp.status_code in (202, 204) or not resp.text.strip():
        return new_sid, {}
    rid = payload.get("id")
    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in ctype:
        return new_sid, _parse_mcp_sse(resp.text, rid if isinstance(rid, int) else None)
    try:
        msg = resp.json()
    except ValueError as exc:
        raise RuntimeError(f"MCP invalid JSON response: {exc}") from exc
    if isinstance(msg, dict) and "error" in msg:
        raise RuntimeError(f"MCP RPC error: {msg['error']}")
    return new_sid, (msg.get("result") or {}) if isinstance(msg, dict) else {}


def _bench_mcp_once(
    cli: httpx.Client,
    mcp_url: str,
    state: dict[str, Any],
    extra_headers: dict[str, str] | None = None,
) -> dict[str, float]:
    if not state.get("initialized"):
        sid, _ = _mcp_post(
            cli,
            mcp_url,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "clientInfo": {"name": "miyori-bench", "version": "0.1"},
                },
            },
            "",
            extra_headers=extra_headers,
        )
        _mcp_post(
            cli,
            mcp_url,
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            sid,
            extra_headers=extra_headers,
        )
        state["session_id"] = sid
        state["initialized"] = True

    state["rid"] = int(state.get("rid") or 1) + 1
    t0 = time.perf_counter()
    new_sid, _ = _mcp_post(
        cli,
        mcp_url,
        {"jsonrpc": "2.0", "id": state["rid"], "method": "tools/list", "params": {}},
        str(state.get("session_id") or ""),
        extra_headers=extra_headers,
    )
    state["session_id"] = new_sid
    return {"call_ms": round((time.perf_counter() - t0) * 1000.0, 2)}


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# Miyori Benchmark Report ({report['timestamp']})",
        "",
        f"- **Model:** `{report.get('model_name', '')}`",
        f"- **Runs / Warmup:** `{report.get('runs')}` / `{report.get('warmup')}`",
        "",
        "| Mode | Metric | Median | p95 | Min | Max | Samples |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for mode, summary in (report.get("results") or {}).items():
        cnt = summary.get("count", 0)
        for metric, stats in (summary.get("metrics") or {}).items():
            lines.append(
                f"| `{mode}` | `{metric}` | {stats['median']} | {stats['p95']} | {stats['min']} | {stats['max']} | {cnt} |"
            )
    regs = report.get("regressions") or []
    if regs:
        lines.extend(["", "## Regressions vs Baseline", ""])
        for r in regs:
            lines.append(
                f"- **{r['mode']}.{r['metric']}**: {r['baseline_median']} -> {r['current_median']} "
                f"(+{r['regression_pct']}%, limit {r['threshold_pct']}%)"
            )
    return "\n".join(lines) + "\n"


def _load_default_env() -> None:
    """Load MIYORI_ENV_FILE or standard miyori.env defaults so CLI works outside systemd."""
    explicit_env = os.environ.get("MIYORI_ENV_FILE")
    if os.environ.get("PYTEST_CURRENT_TEST") and not explicit_env:
        return
    candidates: list[str | Path] = (
        [explicit_env]
        if explicit_env
        else [
            ROOT / "config" / "miyori" / "miyori.env",
            ROOT / "config" / "miyori.env",
        ]
    )
    for item in candidates:
        if not item:
            continue
        p = Path(item)
        if not p.is_file():
            continue
        try:
            lines = p.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            clean = line.strip()
            if not clean or clean.startswith("#") or "=" not in clean:
                continue
            k, _, v = clean.partition("=")
            os.environ.setdefault(k.strip(), os.path.expandvars(v.strip().strip('"').strip("'")))


def run_benchmark(argv: list[str] | None = None) -> int:
    _load_default_env()
    parser = argparse.ArgumentParser(description="Miyori median/p95 benchmark CLI (T-4.2)")
    parser.add_argument("--mode", choices=["raw", "agent", "mcp", "all"], default="raw")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--model-url", default=os.environ.get("MIYORI_MODEL_BASE", "http://127.0.0.1:8003"))
    parser.add_argument("--model-name", default="")
    parser.add_argument("--agent-url", default="http://127.0.0.1:9444")
    parser.add_argument("--mcp-url", default="")
    parser.add_argument("--mcp-auth", default="")
    parser.add_argument("--user", default=os.environ.get("MIYORI_USER", "miyori"))
    parser.add_argument("--password", default=os.environ.get("MIYORI_PASS", ""))
    parser.add_argument("--prompt", default="Reply with the single word pong.")
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--out-dir", default=str(ROOT / "benchmarks" / "reports"))
    parser.add_argument("--baseline", default="")
    parser.add_argument("--fail-regression-pct", type=float, default=0.0)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)

    modes = ["raw", "agent", "mcp"] if args.mode == "all" else [args.mode]
    runs = max(1, int(args.runs))
    warmup = max(0, int(args.warmup))

    results: dict[str, Any] = {}
    resolved_model = args.model_name.strip()
    if "raw" in modes:
        trust_raw = not is_local_url(args.model_url)
        with httpx.Client(trust_env=trust_raw) as raw_cli:
            resolved_model = _resolve_model_name(raw_cli, args.model_url, args.model_name)
            for _ in range(warmup):
                _bench_raw_once(raw_cli, args.model_url, resolved_model, args.prompt, args.max_tokens)
            samples = [_bench_raw_once(raw_cli, args.model_url, resolved_model, args.prompt, args.max_tokens) for _ in range(runs)]
            results["raw"] = summarize_samples(samples)

    if "agent" in modes:
        with httpx.Client(trust_env=not is_local_url(args.agent_url)) as agent_cli:
            for _ in range(warmup):
                _bench_agent_once(agent_cli, args.agent_url, resolved_model, args.prompt, args.user, args.password)
            samples = [
                _bench_agent_once(agent_cli, args.agent_url, resolved_model, args.prompt, args.user, args.password)
                for _ in range(runs)
            ]
            results["agent"] = summarize_samples(samples)

    if "mcp" in modes:
        mcp_url, mcp_hdrs = _discover_mcp_target(args.mcp_url, args.mcp_auth)
        if not mcp_url:
            raise SystemExit("mcp mode requires --mcp-url or an HTTP server entry in mcp.json")
        mcp_state: dict[str, Any] = {}
        with httpx.Client(trust_env=not is_local_url(mcp_url)) as mcp_cli:
            for _ in range(warmup):
                _bench_mcp_once(mcp_cli, mcp_url, mcp_state, extra_headers=mcp_hdrs)
            samples = [_bench_mcp_once(mcp_cli, mcp_url, mcp_state, extra_headers=mcp_hdrs) for _ in range(runs)]
            results["mcp"] = summarize_samples(samples)

    now = datetime.now(timezone.utc)
    report: dict[str, Any] = {
        "timestamp": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model_name": resolved_model,
        "runs": runs,
        "warmup": warmup,
        "results": results,
        "regressions": [],
    }

    exit_code = 0
    if args.baseline:
        base_data = json.loads(Path(args.baseline).read_text(encoding="utf-8-sig"))
        regressions = compare_baseline(report, base_data, threshold_pct=float(args.fail_regression_pct))
        report["regressions"] = regressions
        if regressions:
            exit_code = 2

    md = render_markdown(report)
    if not args.no_write:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = now.strftime("%Y%m%d-%H%M%S")
        (out_dir / f"bench-{stamp}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        (out_dir / f"bench-{stamp}.md").write_text(md, encoding="utf-8")

    print(md, end="")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(run_benchmark())
