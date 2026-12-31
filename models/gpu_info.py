"""Stdlib-only NVIDIA GPU query and CSV parser shared across models, agent, and hub.

Kept free of FastAPI/httpx imports so CLI tools and `models.registry` remain lightweight.
"""
from __future__ import annotations

import math
import subprocess
from typing import Any, Callable

_BASIC_QUERY = "index,name,memory.used,memory.total,utilization.gpu,temperature.gpu"
_EXTENDED_QUERY = (
    "index,name,utilization.gpu,memory.used,memory.free,memory.total,"
    "temperature.gpu,power.draw,power.limit"
)


def parse_gpu_float(val: str) -> float | None:
    tok = (val or "").strip()
    if not tok or tok.startswith("[") or tok.lower() in ("n/a", "na", "none"):
        return None
    try:
        out = float(tok)
        return out if math.isfinite(out) else None
    except (ValueError, OverflowError):
        return None


def parse_gpu_int(val: str, *, required: bool = False) -> int | None:
    parsed = parse_gpu_float(val)
    if parsed is None:
        return None if required else 0
    return int(round(parsed))


def _is_valid_gpu_metric_token(val: str) -> bool:
    """True if token is a numeric value or nvidia-smi N/A sentinel, rejecting GPU name text."""
    tok = (val or "").strip()
    if not tok:
        return False
    if (tok.startswith("[") and tok.endswith("]")) or tok.lower() in ("n/a", "na", "none"):
        return True
    try:
        float(tok)
        return True
    except (ValueError, OverflowError):
        return False


def parse_nvidia_smi_csv(stdout: str, *, extended: bool = False) -> list[dict[str, Any]]:
    """Parse nvidia-smi CSV output (9/8/6/4-column formats) leniently with format fallthrough."""
    rows: list[dict[str, Any]] = []
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line or "," not in line:
            continue
        idx_s, rest = line.split(",", 1)
        idx = parse_gpu_int(idx_s, required=True)
        if idx is None or idx < 0:
            continue
        if extended:
            # Expected 9-column: index, name, util, used, free, total, temp, power, limit
            tail = [p.strip() for p in rest.rsplit(",", 7)]
            if len(tail) == 8:
                name, util_s, used_s, free_s, total_s, temp_s, pwr_s, lim_s = tail
                total_mib = parse_gpu_int(total_s, required=True)
                if (
                    total_mib is not None
                    and total_mib > 0
                    and all(_is_valid_gpu_metric_token(t) for t in (util_s, used_s, free_s, total_s, temp_s, pwr_s, lim_s))
                ):
                    used_mib = max(0, parse_gpu_int(used_s, required=False) or 0)
                    free_opt = parse_gpu_int(free_s, required=True)
                    free_mib = min(total_mib, max(0, free_opt)) if free_opt is not None else max(0, total_mib - used_mib)
                    util_f = parse_gpu_float(util_s)
                    temp_f = parse_gpu_float(temp_s)
                    rows.append({
                        "index": idx,
                        "name": name,
                        "used_mib": used_mib,
                        "free_mib": free_mib,
                        "total_mib": total_mib,
                        "util_pct": util_f,
                        "util": int(round(util_f)) if util_f is not None else 0,
                        "temp_c": temp_f,
                        "temp": int(round(temp_f)) if temp_f is not None else 0,
                        "power_w": parse_gpu_float(pwr_s),
                        "power_limit_w": parse_gpu_float(lim_s),
                    })
                    continue

            # Tolerate 8-column legacy telemetry rows (without memory.free)
            tail7 = [p.strip() for p in rest.rsplit(",", 6)]
            if len(tail7) == 7:
                name, util_s, used_s, total_s, temp_s, pwr_s, lim_s = tail7
                total_mib = parse_gpu_int(total_s, required=True)
                if (
                    total_mib is not None
                    and total_mib > 0
                    and all(_is_valid_gpu_metric_token(t) for t in (util_s, used_s, total_s, temp_s, pwr_s, lim_s))
                ):
                    used_mib = max(0, parse_gpu_int(used_s, required=False) or 0)
                    util_f = parse_gpu_float(util_s)
                    temp_f = parse_gpu_float(temp_s)
                    rows.append({
                        "index": idx,
                        "name": name,
                        "used_mib": used_mib,
                        "free_mib": max(0, total_mib - used_mib),
                        "total_mib": total_mib,
                        "util_pct": util_f,
                        "util": int(round(util_f)) if util_f is not None else 0,
                        "temp_c": temp_f,
                        "temp": int(round(temp_f)) if temp_f is not None else 0,
                        "power_w": parse_gpu_float(pwr_s),
                        "power_limit_w": parse_gpu_float(lim_s),
                    })
                    continue

        # 6-column basic format: index, name, used, total, util, temp
        tail5 = [p.strip() for p in rest.rsplit(",", 4)]
        if len(tail5) == 5:
            name, used_s, total_s, util_s, temp_s = tail5
            total_mib = parse_gpu_int(total_s, required=True)
            if (
                total_mib is not None
                and total_mib > 0
                and all(_is_valid_gpu_metric_token(t) for t in (used_s, total_s, util_s, temp_s))
            ):
                used_mib = max(0, parse_gpu_int(used_s, required=False) or 0)
                util_f = parse_gpu_float(util_s)
                temp_f = parse_gpu_float(temp_s)
                rows.append({
                    "index": idx,
                    "name": name,
                    "used_mib": used_mib,
                    "free_mib": max(0, total_mib - used_mib),
                    "total_mib": total_mib,
                    "util_pct": util_f,
                    "util": int(round(util_f)) if util_f is not None else 0,
                    "temp_c": temp_f,
                    "temp": int(round(temp_f)) if temp_f is not None else 0,
                    "power_w": None,
                    "power_limit_w": None,
                })
                continue

        # 4-column memory-summary format: index, name, free, total
        tail3 = [p.strip() for p in rest.rsplit(",", 2)]
        if len(tail3) != 3:
            continue
        name, free_s, total_s = tail3
        free_opt = parse_gpu_int(free_s, required=True)
        total_mib = parse_gpu_int(total_s, required=True)
        if free_opt is None or total_mib is None or total_mib <= 0:
            continue
        free_mib = min(total_mib, max(0, free_opt))
        rows.append({
            "index": idx,
            "name": name,
            "used_mib": max(0, total_mib - free_mib),
            "free_mib": free_mib,
            "total_mib": total_mib,
            "util_pct": None,
            "util": 0,
            "temp_c": None,
            "temp": 0,
            "power_w": None,
            "power_limit_w": None,
        })
    return rows


def query_nvidia_gpus(
    timeout: float = 6.0,
    *,
    extended: bool = False,
    raise_on_error: bool = False,
    runner: Callable[..., Any] = subprocess.run,
) -> list[dict[str, Any]]:
    """Run nvidia-smi and parse GPU rows into normalized dictionaries."""
    query = _EXTENDED_QUERY if extended else _BASIC_QUERY
    cmd = ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"]
    try:
        proc = runner(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        if raise_on_error:
            raise
        return []
    rc = getattr(proc, "returncode", 0)
    stdout = getattr(proc, "stdout", "") or ""
    if rc and rc != 0:
        if raise_on_error:
            raise subprocess.CalledProcessError(rc, cmd, output=stdout, stderr=getattr(proc, "stderr", ""))
        return []
    return parse_nvidia_smi_csv(stdout, extended=extended)
