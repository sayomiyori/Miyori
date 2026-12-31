"""Lightweight server, GPU & inference engine telemetry collector.

Polls the active local inference engine (`/v1/stats` on seppia or `/health` on
llama.cpp), queries GPU stats read-only via `nvidia-smi`, computes delta CPU load
on Linux `/proc/stat` (with safe Windows fallback), and exports both JSON for
Miyori's HUD / monitoring page and OpenMetrics/Prometheus text format.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import platform
import shutil
import subprocess
import threading
import time
from typing import Any

import httpx

try:
    from models import registry as model_registry
except ImportError:
    model_registry = None  # type: ignore[assignment]

from . import core, ctx_index as ctx_index_mod

_prev_cpu_sample: tuple[int, int] | None = None


def _to_float(val: str) -> float | None:
    clean = (val or "").strip()
    if not clean or clean.upper() in ("[N/A]", "N/A", "NONE", "[NOT SUPPORTED]"):
        return None
    try:
        return float(clean)
    except ValueError:
        return None


def _to_int(val: str) -> int | None:
    f = _to_float(val)
    return int(round(f)) if f is not None else None


def _read_gpus_nvidia_smi() -> list[dict[str, Any]]:
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,"
                "temperature.gpu,power.draw,power.limit",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    gpus: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        if not line.strip() or "," not in line:
            continue
        idx_s, rest = line.split(",", 1)
        idx = _to_int(idx_s)
        if idx is None:
            continue
        tail = [p.strip() for p in rest.rsplit(",", 6)]
        if len(tail) == 7:
            name, util_s, used_s, total_s, temp_s, pwr_s, lim_s = tail
        else:
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 5:
                continue
            name = parts[1]
            util_s = parts[2]
            used_s = parts[3]
            total_s = parts[4]
            temp_s = parts[5] if len(parts) > 5 else ""
            pwr_s = parts[6] if len(parts) > 6 else ""
            lim_s = parts[7] if len(parts) > 7 else ""
        used_mib = _to_int(used_s) or 0
        total_mib = _to_int(total_s) or 0
        gpus.append({
            "index": idx,
            "name": name,
            "util_pct": _to_float(util_s),
            "used_mib": used_mib,
            "total_mib": total_mib,
            "temp_c": _to_float(temp_s) if temp_s else None,
            "power_w": _to_float(pwr_s) if pwr_s else None,
            "power_limit_w": _to_float(lim_s) if lim_s else None,
        })
    return gpus


def _read_linux_cpu_pct() -> float | None:
    global _prev_cpu_sample
    proc_stat = Path("/proc/stat")
    if not proc_stat.is_file():
        return None

    def _sample() -> tuple[int, int] | None:
        try:
            first = proc_stat.read_text(encoding="utf-8", errors="replace").splitlines()[0]
        except (OSError, IndexError):
            return None
        if not first.startswith("cpu "):
            return None
        nums = [int(x) for x in first.split()[1:] if x.isdigit()]
        if len(nums) < 4:
            return None
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        total = sum(nums)
        return total, idle

    cur = _sample()
    if cur is None:
        return None
    prev = _prev_cpu_sample
    if prev is None:
        time.sleep(0.04)
        cur2 = _sample()
        _prev_cpu_sample = cur2 or cur
        if cur2 is None:
            return None
        prev, cur = cur, cur2
    else:
        _prev_cpu_sample = cur

    dt = cur[0] - prev[0]
    di = cur[1] - prev[1]
    if dt <= 0:
        return None
    return round(max(0.0, min(100.0, ((dt - di) / dt) * 100.0)), 1)


def _read_linux_sys() -> dict[str, Any]:
    cpu_name = "CPU"
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        try:
            for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith("model name"):
                    _, _, rhs = line.partition(":")
                    if rhs.strip():
                        cpu_name = rhs.strip()
                        break
        except OSError:
            pass

    mem_tot = mem_avail = swap_tot = swap_free = 0
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                key, _, rest = line.partition(":")
                val_kb = _to_int(rest.split()[0]) if rest.strip() else 0
                val_b = (val_kb or 0) * 1024
                if key == "MemTotal":
                    mem_tot = val_b
                elif key == "MemAvailable":
                    mem_avail = val_b
                elif key == "SwapTotal":
                    swap_tot = val_b
                elif key == "SwapFree":
                    swap_free = val_b
        except OSError:
            pass

    return {
        "cpu_name": cpu_name,
        "cpu_pct": _read_linux_cpu_pct(),
        "ram_used_bytes": max(0, mem_tot - mem_avail),
        "ram_total_bytes": mem_tot,
        "swap_used_bytes": max(0, swap_tot - swap_free),
        "swap_total_bytes": swap_tot,
    }


def _read_windows_sys() -> dict[str, Any]:
    cpu_name = platform.processor() or os.environ.get("PROCESSOR_IDENTIFIER") or "Windows CPU"
    ram_total = ram_used = swap_total = swap_used = 0
    try:
        class _MEMSTAT(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        st = _MEMSTAT()
        st.dwLength = ctypes.sizeof(_MEMSTAT)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
            ram_total = int(st.ullTotalPhys)
            ram_used = max(0, ram_total - int(st.ullAvailPhys))
            swap_total = max(0, int(st.ullTotalPageFile) - ram_total)
            swap_free = max(0, int(st.ullAvailPageFile) - int(st.ullAvailPhys))
            swap_used = max(0, swap_total - swap_free)
    except (AttributeError, OSError):
        pass
    return {
        "cpu_name": cpu_name,
        "cpu_pct": None,
        "ram_used_bytes": ram_used,
        "ram_total_bytes": ram_total,
        "swap_used_bytes": swap_used,
        "swap_total_bytes": swap_total,
    }


def _read_system_info(seppia_sys: dict[str, Any] | None = None) -> dict[str, Any]:
    if os.name == "nt":
        sys_info = _read_windows_sys()
    else:
        sys_info = _read_linux_sys()
    if isinstance(seppia_sys, dict):
        if seppia_sys.get("cpu_name"):
            sys_info["cpu_name"] = seppia_sys["cpu_name"]
        if sys_info.get("cpu_pct") is None and seppia_sys.get("cpu_pct") is not None:
            sys_info["cpu_pct"] = seppia_sys["cpu_pct"]
        if seppia_sys.get("ram_total_bytes"):
            sys_info["ram_total_bytes"] = int(seppia_sys["ram_total_bytes"])
            sys_info["ram_used_bytes"] = int(seppia_sys.get("ram_used_bytes") or 0)
        if seppia_sys.get("swap_total_bytes"):
            sys_info["swap_total_bytes"] = int(seppia_sys["swap_total_bytes"])
            sys_info["swap_used_bytes"] = int(seppia_sys.get("swap_used_bytes") or 0)

    try:
        target = core.WORKSPACE if core.WORKSPACE.exists() else Path.cwd()
        du = shutil.disk_usage(target)
        sys_info["disk"] = {
            "path": str(target),
            "used_bytes": du.used,
            "total_bytes": du.total,
            "free_bytes": du.free,
        }
    except OSError:
        sys_info["disk"] = None
    return sys_info


def _probe_engine() -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Probe active local inference engine (/v1/stats for seppia, /health fallback)."""
    default_id = ""
    candidates: list[tuple[str, str, str, str]] = []
    try:
        default_id = core.default_model()
        base, mname, _, proto, _ = core.endpoint_info(default_id)
    except RuntimeError:
        base, mname, proto = "", "", ""
    cards: list[dict[str, Any]] = []
    if model_registry is not None:
        try:
            cards = model_registry.status().get("models") or []
        except Exception:
            pass
    by_id = {card["id"]: card for card in cards}
    default_card = by_id.get(default_id) or {}
    if proto == "local" and base and (default_card.get("context") or {}).get("max") != 0:
        candidates.append((default_id, base, mname, default_card.get("backend") or "local"))
    for card in cards:
        if card["id"] == default_id or (card.get("context") or {}).get("max") == 0:
            continue
        cbase = (card.get("base") or "").strip()
        backend_name = card.get("backend") or "local"
        if cbase and (backend_name != "external" or "127.0.0.1" in cbase or "localhost" in cbase):
            candidates.append((card["id"], cbase, card.get("label") or card["id"], backend_name))

    raw_stats: dict[str, Any] | None = None
    active_model = default_id
    active_model_id = default_id
    online = False
    backend = "local"

    with httpx.Client(timeout=1.5, trust_env=False) as cli:
        for cid, cbase, cname, kind in candidates:
            url_base = cbase.rstrip("/")
            try:
                r = cli.get(f"{url_base}/v1/stats")
                if r.status_code == 200:
                    data = r.json()
                    if isinstance(data, dict) and ("kv" in data or "last_request" in data or "gpu" in data):
                        raw_stats = data
                        active_model = str(data.get("model") or cname or cid)
                        active_model_id = cid
                        online = True
                        backend = kind
                        break
            except (httpx.HTTPError, ValueError):
                pass
            try:
                hr = cli.get(f"{url_base}/health")
                if hr.status_code == 200:
                    hdata = hr.json() if hr.headers.get("content-type", "").startswith("application/json") else {}
                    active_model = str((hdata or {}).get("model") or cname or cid)
                    active_model_id = cid
                    online = True
                    backend = kind
                    raw_stats = {
                        "model": active_model,
                        "queue": {"running": (hdata or {}).get("running", 0), "waiting": (hdata or {}).get("waiting", 0)},
                    }
                    break
            except (httpx.HTTPError, ValueError):
                pass

    kv = (raw_stats or {}).get("kv") or {}
    lr = (raw_stats or {}).get("last_request") or {}
    drafter = (raw_stats or {}).get("drafter") or {}
    queue = (raw_stats or {}).get("queue") or {}
    engine = {
        "online": online,
        "model": active_model,
        "model_id": active_model_id,
        "backend": backend,
        "precision": str((raw_stats or {}).get("precision") or ""),
        "has_vision": bool((raw_stats or {}).get("has_vision", False)),
        "drafter": {
            "kind": str(drafter.get("kind") or "none"),
            "min_confidence": drafter.get("min_confidence"),
        },
        "kv": {
            "format": str(kv.get("format") or ""),
            "bytes": int(kv.get("bytes") or 0),
            "used_tokens": int(kv.get("used_tokens") or 0),
            "max_tokens": int(kv.get("max_tokens") or 0),
        },
        "queue": {
            "running": 1 if queue.get("running") is True else int(queue.get("running") or 0),
            "waiting": int(queue.get("waiting") or 0),
            "max_queue": int(queue.get("max_queue") or 0),
        },
        "last_request": {
            "prompt_tokens": int(lr.get("prompt_tokens") or 0),
            "reused_tokens": int(lr.get("reused_tokens") or 0),
            "generated_tokens": int(lr.get("generated_tokens") or 0),
            "prefill_s": float(lr.get("prefill_s") or 0.0),
            "decode_s": float(lr.get("decode_s") or 0.0),
            "ttft_s": float(lr.get("ttft_s") or 0.0),
            "prefill_tok_s": float(lr.get("prefill_tok_s") or 0.0),
            "decode_tok_s": float(lr.get("decode_tok_s") or 0.0),
            "spec_tokens_per_round": float(lr.get("spec_tokens_per_round") or 0.0),
        },
    }
    return engine, raw_stats


def _compute_regression(decode_tok_s: float, generated_tokens: int | None = None) -> dict[str, Any]:
    raw_base = (os.environ.get("MIYORI_BASELINE_DECODE_TPS") or "").strip()
    try:
        baseline = max(0.0, float(raw_base)) if raw_base else 0.0
    except ValueError:
        baseline = 0.0
    cur = max(0.0, float(decode_tok_s or 0.0))
    gen = int(generated_tokens) if generated_tokens is not None else 0
    sample_skipped = bool(generated_tokens is not None and 0 < gen < 32)
    if baseline > 0.0 and cur > 0.0 and not sample_skipped:
        reg_pct = round(max(0.0, ((baseline - cur) / baseline) * 100.0), 2)
        alert = reg_pct > 3.0
    else:
        reg_pct = 0.0
        alert = False
    return {
        "baseline_tps": round(baseline, 2),
        "current_tps": round(cur, 2),
        "regression_pct": reg_pct,
        "threshold_pct": 3.0,
        "alert": alert,
        "sample_skipped": sample_skipped,
    }


_TELEMETRY_CACHE_LOCK = threading.Lock()
_TELEMETRY_FETCH_LOCK = threading.Lock()
_TELEMETRY_CACHE: dict[str, Any] = {}


def clear_cache() -> None:
    """Clear the short-lived host/engine telemetry TTL cache."""
    with _TELEMETRY_CACHE_LOCK:
        _TELEMETRY_CACHE.clear()


def _read_cached_telemetry(fn_key: tuple[int, int, int], ttl: float) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]] | None:
    if ttl <= 0.0:
        return None
    now = time.monotonic()
    with _TELEMETRY_CACHE_LOCK:
        if (
            _TELEMETRY_CACHE.get("fn_key") == fn_key
            and (now - float(_TELEMETRY_CACHE.get("at") or 0.0)) < ttl
        ):
            return _TELEMETRY_CACHE["engine"], _TELEMETRY_CACHE["gpus"], _TELEMETRY_CACHE["system"]
    return None


def collect_telemetry(owner: str | None = None, allow_legacy: bool = False) -> dict[str, Any]:
    ttl = max(0.0, float(os.environ.get("MIYORI_TELEMETRY_CACHE_TTL", "2.0")))
    fn_key = (id(_probe_engine), id(_read_gpus_nvidia_smi), id(_read_system_info))
    cached = _read_cached_telemetry(fn_key, ttl)
    if cached is not None:
        engine, gpus, system = cached
    else:
        with _TELEMETRY_FETCH_LOCK:
            cached = _read_cached_telemetry(fn_key, ttl)
            if cached is not None:
                engine, gpus, system = cached
            else:
                engine, raw_stats = _probe_engine()
                gpus = _read_gpus_nvidia_smi()
                if not gpus and isinstance((raw_stats or {}).get("gpu"), dict):
                    sg = raw_stats["gpu"]  # type: ignore[index]
                    gpus = [{
                        "index": 0,
                        "name": str(sg.get("name") or "GPU 0"),
                        "util_pct": sg.get("util_pct"),
                        "used_mib": int(round((sg.get("vram_used_bytes") or 0) / (1024 * 1024))),
                        "total_mib": int(round((sg.get("vram_total_bytes") or 0) / (1024 * 1024))),
                        "temp_c": sg.get("temp_c"),
                        "power_w": sg.get("power_w"),
                        "power_limit_w": sg.get("power_limit_w"),
                    }]
                system = _read_system_info((raw_stats or {}).get("system") if raw_stats else None)
                if ttl > 0.0:
                    with _TELEMETRY_CACHE_LOCK:
                        _TELEMETRY_CACHE.update({
                            "fn_key": fn_key,
                            "at": time.monotonic(),
                            "engine": engine,
                            "gpus": gpus,
                            "system": system,
                        })

    ctx_vault = ctx_index_mod.stats(owner=owner, allow_legacy=allow_legacy)
    lr = engine.get("last_request") or {}
    decode_tps = float(lr.get("decode_tok_s") or 0.0)
    gen_tokens = int(lr.get("generated_tokens") or 0)
    return {
        "ts": time.time(),
        "hostname": platform.node(),
        "platform": platform.system(),
        "engine": engine,
        "gpus": gpus,
        "system": system,
        "ctx_vault": ctx_vault,
        "regression": _compute_regression(decode_tps, generated_tokens=gen_tokens),
        "models_metrics": core.snapshot_model_metrics(),
    }


def _escape_prom_label(value: Any) -> str:
    raw = "" if value is None else str(value)
    return (
        raw
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "")
    )


def format_prometheus(snap: dict[str, Any]) -> str:
    eng = snap.get("engine") or {}
    lr = eng.get("last_request") or {}
    kv = eng.get("kv") or {}
    sys_info = snap.get("system") or {}
    ctx = snap.get("ctx_vault") or {}

    lines = [
        "# HELP miyori_engine_online Local LLM engine health (1=online, 0=offline)",
        "# TYPE miyori_engine_online gauge",
        f"miyori_engine_online {1 if eng.get('online') else 0}",
        "# HELP miyori_engine_decode_tps Last decode throughput in tokens/s",
        "# TYPE miyori_engine_decode_tps gauge",
        f"miyori_engine_decode_tps {float(lr.get('decode_tok_s') or 0.0):.3f}",
        "# HELP miyori_engine_prefill_tps Last prefill throughput in tokens/s",
        "# TYPE miyori_engine_prefill_tps gauge",
        f"miyori_engine_prefill_tps {float(lr.get('prefill_tok_s') or 0.0):.3f}",
        "# HELP miyori_engine_ttft_seconds Last time-to-first-token in seconds",
        "# TYPE miyori_engine_ttft_seconds gauge",
        f"miyori_engine_ttft_seconds {float(lr.get('ttft_s') or 0.0):.4f}",
        "# HELP miyori_engine_kv_used_tokens Active KV cache tokens",
        "# TYPE miyori_engine_kv_used_tokens gauge",
        f"miyori_engine_kv_used_tokens {int(kv.get('used_tokens') or 0)}",
        "# HELP miyori_engine_kv_max_tokens Configured KV cache capacity",
        "# TYPE miyori_engine_kv_max_tokens gauge",
        f"miyori_engine_kv_max_tokens {int(kv.get('max_tokens') or 524288)}",
        "# HELP miyori_gpu_vram_used_mib GPU VRAM used in MiB",
        "# TYPE miyori_gpu_vram_used_mib gauge",
        "# HELP miyori_gpu_vram_total_mib GPU VRAM total in MiB",
        "# TYPE miyori_gpu_vram_total_mib gauge",
        "# HELP miyori_gpu_util_percent GPU compute utilization percent",
        "# TYPE miyori_gpu_util_percent gauge",
        "# HELP miyori_gpu_temp_celsius GPU temperature in Celsius",
        "# TYPE miyori_gpu_temp_celsius gauge",
        "# HELP miyori_gpu_power_watts GPU board power draw in Watts",
        "# TYPE miyori_gpu_power_watts gauge",
    ]
    for g in snap.get("gpus") or []:
        idx = _escape_prom_label(g.get("index", 0))
        name = _escape_prom_label(g.get("name"))
        lbl = f'gpu="{idx}",name="{name}"'
        lines.append(f"miyori_gpu_vram_used_mib{{{lbl}}} {int(g.get('used_mib') or 0)}")
        lines.append(f"miyori_gpu_vram_total_mib{{{lbl}}} {int(g.get('total_mib') or 0)}")
        if g.get("util_pct") is not None:
            lines.append(f"miyori_gpu_util_percent{{{lbl}}} {float(g['util_pct']):.1f}")
        if g.get("temp_c") is not None:
            lines.append(f"miyori_gpu_temp_celsius{{{lbl}}} {float(g['temp_c']):.1f}")
        if g.get("power_w") is not None:
            lines.append(f"miyori_gpu_power_watts{{{lbl}}} {float(g['power_w']):.2f}")

    if sys_info.get("cpu_pct") is not None:
        lines.extend([
            "# HELP miyori_host_cpu_percent Host CPU utilization percent",
            "# TYPE miyori_host_cpu_percent gauge",
            f"miyori_host_cpu_percent {float(sys_info['cpu_pct']):.1f}",
        ])
    lines.extend([
        "# HELP miyori_host_ram_used_bytes Host RAM used in bytes",
        "# TYPE miyori_host_ram_used_bytes gauge",
        f"miyori_host_ram_used_bytes {int(sys_info.get('ram_used_bytes') or 0)}",
        "# HELP miyori_ctx_vault_saved_bytes Bytes saved via SQLite FTS5 Context Vault",
        "# TYPE miyori_ctx_vault_saved_bytes gauge",
        f"miyori_ctx_vault_saved_bytes {int(ctx.get('saved_bytes') or 0)}",
    ])
    reg = snap.get("regression") or {}
    lines.extend([
        "# HELP miyori_direct_decode_regression_pct Percent drop in direct decode tok/s below baseline",
        "# TYPE miyori_direct_decode_regression_pct gauge",
        f"miyori_direct_decode_regression_pct {float(reg.get('regression_pct') or 0.0):.2f}",
        "# HELP miyori_direct_regression_alert 1 when direct decode tok/s regressed >3% below baseline",
        "# TYPE miyori_direct_regression_alert gauge",
        f"miyori_direct_regression_alert {1 if reg.get('alert') else 0}",
    ])
    return "\n".join(lines) + "\n"
