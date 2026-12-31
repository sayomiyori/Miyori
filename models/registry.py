"""Model switchboard: profiles, GPU pinning, roles, on-demand engines.

One GPU - one model. The catalog `profiles.json` holds the layout: every profile
declares its GPUs, port, model file and extra arguments. Engines are started
with `CUDA_VISIBLE_DEVICES`, so a card is handed to exactly one model and the
neighbours cannot creep into its memory.

Roles (`agent`, `chat`, `media`, ...) are labels for "which model serves this
entry point right now". Switching a role writes the catalog, starts the wanted
model and stops the profiles that share its cards or port.

All state is a file (`state.json`) guarded by `flock`: the board and the agent
daemon rewrite the layout from different processes.

Context policy (see ARCHITECTURE.md): the platform default is 512K tokens. A
profile may declare a larger ceiling in `context.max`; a request that does not
fit must be rejected, never silently truncated.
"""
from __future__ import annotations

import concurrent.futures
import contextlib
import ipaddress
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

ROOT = Path(os.environ.get("MIYORI_ROOT", Path.home() / "miyori"))
MODELS_DIR = Path(os.environ.get("MIYORI_MODELS_DIR", ROOT / "models"))
_DEFAULT_CATALOG = MODELS_DIR / "profiles.json"
CATALOG = Path(os.environ.get("MIYORI_MODELS_FILE", _DEFAULT_CATALOG))
_INITIAL_CATALOG = CATALOG
STATE = Path(os.environ.get("MIYORI_MODELS_STATE", MODELS_DIR / "state.json"))
LOCK = Path(os.environ.get("MIYORI_MODELS_LOCK", MODELS_DIR / "state.lock"))
SWITCH_LOCK_FILE = Path(os.environ.get("MIYORI_MODELS_SWITCH_LOCK", MODELS_DIR / "switch.lock"))
_INITIAL_SWITCH_LOCK_FILE = SWITCH_LOCK_FILE
SWITCH_LOCK_TIMEOUT = max(1.0, float(os.environ.get("MIYORI_MODELS_SWITCH_LOCK_TIMEOUT", "120")))
LOG_DIR = Path(os.environ.get("MIYORI_MODELS_LOG", ROOT / "logs"))
LLAMA = os.environ.get("MIYORI_LLAMA_BIN", str(ROOT / "bin" / "llama-server"))
VLLM = os.environ.get("MIYORI_VLLM_BIN", str(Path.home() / ".local/share/miyori/vllm/bin/vllm"))
# seppia is the engine of record for qwen4-35b-a3b on this rig (see the lab repo):
# `seppia serve --drafter dflash2 --quant kv=seal2 --embed-host --ctx 524288`.
SEPPIA = os.environ.get("MIYORI_SEPPIA_BIN", str(ROOT / "bin" / "seppia"))
BOOT_TIMEOUT = int(os.environ.get("MIYORI_MODEL_BOOT_TIMEOUT", "300"))
STOP_TIMEOUT = int(os.environ.get("MIYORI_MODEL_STOP_TIMEOUT", "20"))

# Platform-wide context budget. Every profile inherits it unless it declares
# its own `context` block.
PLATFORM_CONTEXT_DEFAULT = int(os.environ.get("MIYORI_CONTEXT_DEFAULT", "524288"))

_VALID_THINKING_MODES = frozenset({"toggle", "always", "none"})
_ALWAYS_THINKING_RE = re.compile(
    r"(muse-glimmer|nemochonk|gemini-2\.5-pro|\bo1\b|\bo3\b|\bo4(?:-mini)?\b|deepseek-r1|reasoner|\bqwq\b|\br1\b|-thinking\b)",
    re.IGNORECASE,
)
_NO_THINKING_RE = re.compile(
    r"(gpt-4o|gpt-4\.1|gpt-4-turbo|gpt-3\.5|codestral|whisper|tts-|embedding)",
    re.IGNORECASE,
)
_NON_LLM_ID_RE = re.compile(r"(comfyui|-asr\b|-tts\b)", re.IGNORECASE)


def infer_thinking_mode(model_id: str, spec: dict | None = None) -> str:
    """Return 'always', 'none', or 'toggle' for a catalog model profile."""
    prof = spec if isinstance(spec, dict) else {}
    explicit = str(prof.get("thinking_mode") or "").strip().lower()
    if explicit in _VALID_THINKING_MODES:
        return explicit
    ctx_max = 0
    ctx_block = prof.get("context")
    if isinstance(ctx_block, dict):
        try:
            ctx_max = int(ctx_block.get("max") or 0)
        except (TypeError, ValueError):
            ctx_max = 0
    backend = str(prof.get("backend") or "").strip().lower()
    group = str(prof.get("group") or "").strip().lower()
    mid = str(model_id or "").strip()
    if (backend == "external" and ctx_max == 0) or group == "voice" or _NON_LLM_ID_RE.search(mid):
        return "none"
    probe = " ".join(
        p for p in (mid, str(prof.get("alias") or ""), str(prof.get("label") or "")) if p
    )
    if _ALWAYS_THINKING_RE.search(probe):
        return "always"
    if _NO_THINKING_RE.search(mid):
        return "none"
    return "toggle"


class RegistryError(RuntimeError):
    """The catalog or the state file cannot be read - working blind is worse."""


# ---------------------------------------------------------------- files

def _read_json(path: Path, fallback: dict) -> dict:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return fallback
    except OSError as exc:
        raise RegistryError(f"cannot read {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RegistryError(f"broken JSON in {path}: {exc}") from exc
    return data if isinstance(data, dict) else fallback


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise RegistryError(f"cannot write {path}: {exc}") from exc


_THREAD_LOCK = threading.RLock()
_LOCK_DEPTH = threading.local()
_SWITCH_LOCK = threading.RLock()
_SWITCH_LOCK_DEPTH = threading.local()
_BOOT_PIDS_LOCK = threading.Lock()
_MANAGED_BOOT_PIDS: set[int] = set()


def _switch_lock_path() -> Path:
    if SWITCH_LOCK_FILE != _INITIAL_SWITCH_LOCK_FILE:
        return SWITCH_LOCK_FILE
    return LOCK.parent / "switch.lock"


@contextlib.contextmanager
def _acquire_file_lock(lock_path: Path, timeout: float = 30.0) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+b") as fh:
        if os.name == "nt":
            import msvcrt

            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"0")
                fh.flush()
            fh.seek(0)
            deadline = time.monotonic() + max(0.05, float(timeout))
            locked = False
            while True:
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise RegistryError(f"timed out waiting for registry lock {lock_path}")
                    time.sleep(0.02)
            try:
                yield
            finally:
                if locked:
                    fh.seek(0)
                    with contextlib.suppress(OSError):
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            deadline = time.monotonic() + max(0.05, float(timeout))
            locked = False
            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise RegistryError(f"timed out waiting for registry lock {lock_path}")
                    time.sleep(0.02)
            try:
                yield
            finally:
                if locked:
                    with contextlib.suppress(OSError):
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _lock() -> Iterator[None]:
    with _THREAD_LOCK:
        depth = int(getattr(_LOCK_DEPTH, "depth", 0))
        if depth > 0:
            _LOCK_DEPTH.depth = depth + 1
            try:
                yield
            finally:
                _LOCK_DEPTH.depth = depth
            return
        _LOCK_DEPTH.depth = 1
        try:
            with _acquire_file_lock(LOCK, timeout=30.0):
                yield
        finally:
            _LOCK_DEPTH.depth = 0


@contextlib.contextmanager
def _switch_lock() -> Iterator[None]:
    timeout = max(0.05, float(SWITCH_LOCK_TIMEOUT))
    deadline = time.monotonic() + timeout
    if not _SWITCH_LOCK.acquire(timeout=timeout):
        raise RegistryError(f"timed out waiting for switch lock after {timeout:g}s")
    try:
        depth = int(getattr(_SWITCH_LOCK_DEPTH, "depth", 0))
        if depth > 0:
            _SWITCH_LOCK_DEPTH.depth = depth + 1
            try:
                yield
            finally:
                _SWITCH_LOCK_DEPTH.depth = depth
            return
        _SWITCH_LOCK_DEPTH.depth = 1
        try:
            remaining = max(0.05, deadline - time.monotonic())
            with _acquire_file_lock(_switch_lock_path(), timeout=remaining):
                yield
        finally:
            _SWITCH_LOCK_DEPTH.depth = 0
    finally:
        _SWITCH_LOCK.release()


# ---------------------------------------------------------------- catalog

def _catalog_path() -> Path:
    if CATALOG != _INITIAL_CATALOG:
        return CATALOG
    env_file = (os.environ.get("MIYORI_MODELS_FILE") or "").strip()
    if env_file:
        return Path(env_file)
    return _DEFAULT_CATALOG


def catalog() -> dict:
    cat_path = _catalog_path()
    data = _read_json(cat_path, {"profiles": {}, "roles": {}, "defaults": {}, "policy": {}})
    if "profiles" not in data or not isinstance(data["profiles"], dict):
        raise RegistryError(f"{cat_path} has no profiles section")
    data.setdefault("roles", {})
    data.setdefault("defaults", {})
    data.setdefault("policy", {})
    return data


def excluded_gpus(cat: dict | None = None) -> set[int]:
    """Return GPU indices forbidden by policy (ADR-0009 defaults fail-closed to {1})."""
    env_raw = os.environ.get("MIYORI_EXCLUDED_GPUS")
    if env_raw is not None:
        out: set[int] = set()
        for part in env_raw.split(","):
            s = part.strip()
            if not s:
                continue
            try:
                out.add(int(s))
            except ValueError as exc:
                raise RegistryError(f"invalid MIYORI_EXCLUDED_GPUS token: {s!r}") from exc
        return out
    policy = (cat if isinstance(cat, dict) else catalog()).get("policy") or {}
    raw = policy.get("excluded_gpus")
    if isinstance(raw, list):
        out = set()
        for item in raw:
            if isinstance(item, bool):
                continue
            try:
                out.add(int(item))
            except (TypeError, ValueError):
                continue
        return out
    return {1}


def _env_cuda_gpu_ids(prof_env: Any) -> list[int]:
    if not isinstance(prof_env, dict):
        return []
    out: list[int] = []
    for k, v in prof_env.items():
        if str(k).upper() != "CUDA_VISIBLE_DEVICES":
            continue
        for part in str(v or "").split(","):
            s = part.strip()
            if not s:
                continue
            try:
                out.append(int(s))
            except ValueError:
                continue
    return out


def _check_excluded_gpus(model: str, gpu_ids: list[Any], cat: dict | None = None) -> None:
    blocked = excluded_gpus(cat)
    if not blocked:
        return
    hits = sorted({int(g) for g in (gpu_ids or [])} & blocked)
    if hits:
        joined = ", ".join(str(g) for g in hits)
        raise RegistryError(
            f"{model}: GPU {joined} is excluded by policy (ADR-0009); refusing to assign or launch"
        )


def _profile(cat: dict, model: str) -> dict[str, Any]:
    prof = cat["profiles"].get(model)
    if not isinstance(prof, dict):
        raise RegistryError(f"model is not registered: {model}")
    return prof


def _merged(cat: dict, model: str) -> dict[str, Any]:
    """Profile on top of defaults: anything unset locally comes from defaults."""
    prof = dict(cat["defaults"])
    prof.update(_profile(cat, model))
    prof["id"] = model
    prof.setdefault("backend", "llamacpp")
    prof.setdefault("gpus", [])
    prof.setdefault("args", [])
    prof.setdefault("label", model)
    return prof


def profiles() -> dict[str, dict]:
    cat = catalog()
    return {mid: _merged(cat, mid) for mid in cat["profiles"]}


def roles() -> dict[str, str]:
    return dict(catalog()["roles"])


def model_for_role(role: str) -> str | None:
    return catalog()["roles"].get(role)


_ALLOWED_BACKENDS = frozenset({"llamacpp", "vllm", "seppia", "command", "external"})
_HTTP_LOCKED_PROFILE_KEYS = ("bin", "env", "systemd_unit", "systemd_scope", "subcmd")
_HTTP_COMMAND_LOCKED_KEYS = ("args", "model_path", "cwd")
_HTTP_TOKEN_ENV_RE = re.compile(r"^MIYORI_MODEL_TOKEN_[A-Z0-9_]+$")
_HTTP_SAFE_ARG_VALUE_RE = re.compile(r"^[A-Za-z0-9._:,+-]+$")
_HTTP_OPT_BOOL_VALUES = frozenset({"on", "off", "auto", "true", "false", "1", "0"})
_HTTP_ALLOWED_ARG_SPECS: dict[str, dict[str, Any]] = {
    "llamacpp": {
        "bool": frozenset({
            "--jinja",
            "--flash-attn",
            "-fa",
            "--no-mmap",
            "--mlock",
            "--no-kv-offload",
            "--cont-batching",
            "--no-cont-batching",
            "--metrics",
            "--slots",
            "--no-slots",
            "--no-warmup",
            "--swa-full",
        }),
        "opt_value": {
            "--flash-attn": _HTTP_OPT_BOOL_VALUES,
            "-fa": _HTTP_OPT_BOOL_VALUES,
        },
        "value": frozenset({
            "--reasoning-format",
            "--reasoning-budget",
            "--cache-type-k",
            "--cache-type-v",
            "-ctk",
            "-ctv",
            "--ctx-size",
            "-c",
            "--batch-size",
            "-b",
            "--ubatch-size",
            "-ub",
            "--threads",
            "-t",
            "--threads-batch",
            "-tb",
            "--parallel",
            "-np",
            "--n-gpu-layers",
            "-ngl",
            "--split-mode",
            "-sm",
            "--tensor-split",
            "-ts",
            "--main-gpu",
            "-mg",
            "--rope-scaling",
            "--rope-freq-base",
            "--rope-freq-scale",
            "--temp",
            "--top-k",
            "--top-p",
            "--min-p",
            "--repeat-penalty",
            "--seed",
            "--defrag-thold",
            "--cache-reuse",
            "--fit-ctx",
        }),
    },
    "vllm": {
        "bool": frozenset({
            "--language-model-only",
            "--enable-prefix-caching",
            "--no-enable-prefix-caching",
            "--enable-auto-tool-choice",
            "--enforce-eager",
            "--enable-chunked-prefill",
            "--no-enable-chunked-prefill",
            "--disable-log-requests",
            "--disable-log-stats",
        }),
        "opt_value": {},
        "value": frozenset({
            "--max-num-batched-tokens",
            "--max-num-seqs",
            "--max-model-len",
            "--gpu-memory-utilization",
            "--tool-call-parser",
            "--reasoning-parser",
            "--dtype",
            "--kv-cache-dtype",
            "--quantization",
            "--tensor-parallel-size",
            "--pipeline-parallel-size",
            "--swap-space",
            "--cpu-offload-gb",
            "--block-size",
            "--seed",
            "--generation-config",
            "--max-logprobs",
        }),
    },
    "seppia": {
        "bool": frozenset({
            "--embed-host",
            "--flash-attn",
            "--jinja",
            "--no-warmup",
        }),
        "opt_value": {
            "--flash-attn": _HTTP_OPT_BOOL_VALUES,
        },
        "value": frozenset({
            "--kv-quant",
            "--vision-quant",
            "--n-ctx",
            "--ctx-size",
            "--max-tokens",
            "--batch-size",
            "--threads",
            "--temperature",
            "--top-p",
            "--top-k",
            "--seed",
        }),
    },
}
_CLOUD_METADATA_HOSTS = frozenset({
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
})
_BLOCKED_METADATA_IPS = frozenset({
    "169.254.169.254",
    "169.254.170.2",
    "100.100.100.200",
    "fd00:ec2::254",
})
_NAT64_NETS = (
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
)


def _is_literal_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _parse_noncanonical_ipv4(host: str) -> ipaddress.IPv4Address | None:
    if not host or ":" in host:
        return None
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    nums: list[int] = []
    for part in parts:
        if not part:
            return None
        low = part.lower()
        try:
            if low.startswith("0x"):
                if len(low) == 2:
                    return None
                val = int(low, 16)
            elif len(low) > 1 and low.startswith("0"):
                if not all(ch in "01234567" for ch in low):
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


def _is_blocked_external_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address):
        if any(addr in net for net in _NAT64_NETS):
            return True
        if str(addr).lower() in _BLOCKED_METADATA_IPS:
            return True
        if addr.ipv4_mapped is not None:
            return _is_blocked_external_ip(addr.ipv4_mapped)
        if addr.sixtofour is not None and _is_blocked_external_ip(addr.sixtofour):
            return True
        if addr.teredo is not None:
            server, client = addr.teredo
            if _is_blocked_external_ip(server) or _is_blocked_external_ip(client):
                return True
    if str(addr).lower() in _BLOCKED_METADATA_IPS:
        return True
    return bool(addr.is_link_local or addr.is_multicast or addr.is_unspecified)


def _is_local_url(url: str) -> bool:
    """True when URL points to localhost, loopback, or RFC1918 private LAN space."""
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


def _validate_external_base_url(url: str) -> tuple[str, str]:
    """Validate an external profile base URL against SSRF/metadata/non-canonical IP tricks."""
    clean = (url or "").strip()
    try:
        parts = urlsplit(clean)
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise RegistryError("external base must be a valid http(s) URL") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise RegistryError("external base must be a valid http(s) URL")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise RegistryError("external base must be a valid http(s) URL")
    if host in _CLOUD_METADATA_HOSTS or host in _BLOCKED_METADATA_IPS:
        raise RegistryError(f"external base host is blocked: {host}")
    if _is_literal_ip(host):
        addr = ipaddress.ip_address(host)
        if _is_blocked_external_ip(addr):
            raise RegistryError(f"external base host is blocked: {host}")
        return clean, host
    if _parse_noncanonical_ipv4(host) is not None:
        raise RegistryError(f"non-canonical IP literal is blocked: {host}")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        infos = []
    for info in infos:
        raw_ip = str(info[4][0])
        try:
            addr = ipaddress.ip_address(raw_ip)
        except ValueError:
            continue
        if _is_blocked_external_ip(addr):
            raise RegistryError(f"external base host resolves to blocked address: {host}")
    return clean, host


def _url_origin(url: str) -> tuple[str, str, int] | None:
    clean = (url or "").strip()
    if not clean:
        return None
    try:
        parts = urlsplit(clean)
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").strip().lower().rstrip(".")
        if scheme not in ("http", "https") or not host:
            return None
        port = int(parts.port or (443 if scheme == "https" else 80))
    except ValueError:
        return None
    return scheme, host, port


_HTTP_NEG_NUMBER_RE = re.compile(r"^-[0-9]+(?:\.[0-9]+)?$")


def _is_safe_http_arg_value(val: str) -> bool:
    if not val or ".." in val or "/" in val or "\\" in val:
        return False
    if val.startswith("-"):
        return bool(_HTTP_NEG_NUMBER_RE.fullmatch(val))
    return bool(_HTTP_SAFE_ARG_VALUE_RE.fullmatch(val))


def _validate_http_args(raw_args: Any, backend: str = "llamacpp") -> list[str]:
    if not isinstance(raw_args, list):
        raise RegistryError("args must be a list of strings")
    spec = _HTTP_ALLOWED_ARG_SPECS.get((backend or "").strip().lower())
    bool_flags: frozenset[str] = spec["bool"] if spec else frozenset()
    value_flags: frozenset[str] = spec["value"] if spec else frozenset()
    opt_value_flags: dict[str, frozenset[str]] = spec["opt_value"] if spec else {}

    cleaned: list[str] = []
    expect_value_for: str | None = None
    prev_opt_flag: str | None = None
    for item in raw_args:
        if not isinstance(item, str):
            raise RegistryError("args entries must be strings")
        if any(ch in item for ch in ("\x00", "\r", "\n")):
            raise RegistryError("args entries cannot contain control characters")
        tok = item.strip()
        if not tok:
            continue
        if expect_value_for is not None:
            if not _is_safe_http_arg_value(tok):
                raise RegistryError(f"argument value is forbidden over HTTP for {expect_value_for}: {tok}")
            cleaned.append(tok)
            expect_value_for = None
            prev_opt_flag = None
            continue
        if prev_opt_flag is not None and not tok.startswith("-"):
            if tok.lower() in opt_value_flags.get(prev_opt_flag, frozenset()):
                cleaned.append(tok)
                prev_opt_flag = None
                continue
            raise RegistryError(f"argument flag is forbidden over HTTP: {tok}")
        prev_opt_flag = None
        if not tok.startswith("-"):
            raise RegistryError(f"argument flag is forbidden over HTTP: {tok}")
        has_eq = "=" in tok
        raw_flag, eq_val = tok.split("=", 1) if has_eq else (tok, "")
        flag_key = raw_flag.lower().replace("_", "-") if raw_flag.startswith("--") else raw_flag
        if has_eq:
            if flag_key in value_flags:
                if not _is_safe_http_arg_value(eq_val):
                    raise RegistryError(f"argument value is forbidden over HTTP for {raw_flag}: {eq_val}")
                cleaned.append(tok)
                continue
            if flag_key in opt_value_flags and eq_val.lower() in opt_value_flags[flag_key]:
                cleaned.append(tok)
                continue
            raise RegistryError(f"argument flag is forbidden over HTTP: {raw_flag}")
        if flag_key in value_flags:
            cleaned.append(tok)
            expect_value_for = raw_flag
            continue
        if flag_key in bool_flags:
            cleaned.append(tok)
            if flag_key in opt_value_flags:
                prev_opt_flag = flag_key
            continue
        raise RegistryError(f"argument flag is forbidden over HTTP: {raw_flag}")
    if expect_value_for is not None:
        raise RegistryError(f"argument flag requires a value over HTTP: {expect_value_for}")
    return cleaned


def _validate_http_path(name: str, raw_val: Any) -> None:
    if raw_val is None or raw_val == "":
        return
    if not isinstance(raw_val, str):
        raise RegistryError(f"{name} must be a string")
    if any(ch in raw_val for ch in ("\x00", "\r", "\n")):
        raise RegistryError(f"{name} cannot contain control characters")
    if ".." in Path(raw_val).parts:
        raise RegistryError(f"{name} cannot contain parent directory traversal")


def _as_int_field(name: str, val: Any, *, allow_none: bool = False) -> int | None:
    if val is None and allow_none:
        return None
    if isinstance(val, bool) or not isinstance(val, (int, str)):
        raise RegistryError(f"{name} must be an integer")
    try:
        return int(val)
    except ValueError as exc:
        raise RegistryError(f"{name} must be an integer") from exc


def set_role(role: str, model: str) -> dict:
    if not role or not re.fullmatch(r"[A-Za-z0-9._-]+", role):
        raise RegistryError("role name: letters, digits, . _ -")
    with _lock():
        cat = catalog()
        _profile(cat, model)
        cat["roles"][role] = model
        _write_json(_catalog_path(), cat)
    return {"role": role, "model": model}


def upsert_profile(model: str, spec: dict, *, from_http: bool = False) -> dict:
    if not model or not re.fullmatch(r"[A-Za-z0-9._:/-]+", model):
        raise RegistryError("model name: letters, digits, . _ : / -")
    clean = {k: v for k, v in spec.items() if k not in ("id",)}
    if "backend" in clean and clean["backend"] not in _ALLOWED_BACKENDS:
        raise RegistryError(f"unsupported backend: {clean['backend']!r}")
    for key, allow_none in (("port", False), ("vram_mib", False), ("n_ctx", True), ("n_gpu_layers", True)):
        if key in clean:
            clean[key] = _as_int_field(key, clean[key], allow_none=allow_none)
    if "gpus" in clean:
        raw_gpus = clean["gpus"]
        if not isinstance(raw_gpus, list):
            raise RegistryError("gpus must be a list of integers")
        clean["gpus"] = [_as_int_field("gpus", g, allow_none=False) for g in raw_gpus]
    with _lock():
        cat = catalog()
        if "gpus" in clean or "env" in clean:
            _check_excluded_gpus(
                model,
                list(clean.get("gpus") or []) + _env_cuda_gpu_ids(clean.get("env")),
                cat,
            )
        exists = model in cat["profiles"]
        current = cat["profiles"].get(model) or {}
        if from_http:
            default_backend = str((cat.get("defaults") or {}).get("backend") or "llamacpp")
            cur_backend = str(current.get("backend") or default_backend) if exists else ""
            new_backend = str(
                clean["backend"]
                if "backend" in clean and clean["backend"]
                else (cur_backend if exists else default_backend)
            )
            for key in _HTTP_LOCKED_PROFILE_KEYS:
                if key in clean and clean[key] != current.get(key):
                    raise RegistryError(f"{key} cannot be modified over HTTP")
            if exists and cur_backend == "command":
                if new_backend != "command":
                    raise RegistryError("backend cannot be modified over HTTP for command backend")
                for key in _HTTP_COMMAND_LOCKED_KEYS:
                    if key in clean and clean[key] != current.get(key):
                        raise RegistryError(f"{key} cannot be modified over HTTP for command backend")
            if exists and current.get("bin") and new_backend != cur_backend:
                raise RegistryError("backend cannot be modified over HTTP when bin is declared")
            if new_backend == "command" and (not exists or cur_backend != "command"):
                raise RegistryError("command backend profiles must be declared in profiles.json on disk")
            if "args" in clean and clean["args"] != current.get("args"):
                clean["args"] = _validate_http_args(clean["args"], backend=new_backend)
            elif exists and new_backend != cur_backend and current.get("args"):
                _validate_http_args(current["args"], backend=new_backend)
            for pkey in ("model_path", "cwd", "mmproj", "drafter_path", "chat_template"):
                if pkey in clean and clean[pkey] != current.get(pkey):
                    _validate_http_path(pkey, clean[pkey])
            if "token_env" in clean and clean["token_env"] and clean["token_env"] != current.get("token_env"):
                if not _HTTP_TOKEN_ENV_RE.fullmatch(str(clean["token_env"])):
                    raise RegistryError("token_env over HTTP must match MIYORI_MODEL_TOKEN_*")
                raise RegistryError(
                    "token_env cannot be bound over HTTP; declare it in profiles.json on disk"
                )
            if "base" in clean and clean["base"] and clean["base"] != current.get("base"):
                clean_base, _ = _validate_external_base_url(str(clean["base"]))
                new_origin = _url_origin(clean_base)
                old_origin = _url_origin(str(current.get("base") or ""))
                eff_token_env = clean["token_env"] if "token_env" in clean else current.get("token_env")
                if eff_token_env and new_origin != old_origin:
                    raise RegistryError("clear token_env before changing external base host")
        current.update(clean)
        cat["profiles"][model] = current
        _write_json(_catalog_path(), cat)
    return _merged(catalog(), model)


def drop_profile(model: str) -> dict:
    with _lock():
        cat = catalog()
        if model not in cat["profiles"]:
            raise RegistryError(f"no profile {model}")
        for role, bound in list(cat["roles"].items()):
            if bound == model:
                raise RegistryError(f"model is bound to role {role} - rebind the role first")
        cat["profiles"].pop(model)
        _write_json(_catalog_path(), cat)
    return {"dropped": model}


# ---------------------------------------------------------------- context policy

def context_limits(model: str) -> dict[str, int]:
    """Effective context budget for a model: platform default, profile override.

    Returns {"default": int, "max": int}. `default` is what a client gets when it
    does not ask for anything specific; `max` is the hard ceiling. A profile that
    declares only `max` gets the platform default for `default`, capped by `max`.
    """
    prof = _merged(catalog(), model)
    declared = prof.get("context") or {}
    if not isinstance(declared, dict):
        raise RegistryError(f"{model}: context must be an object")
    if prof["backend"] == "external" and declared.get("max") == 0 and declared.get("default") == 0:
        return {"default": 0, "max": 0}
    try:
        limit_max = int(declared.get("max") or PLATFORM_CONTEXT_DEFAULT)
        limit_default = int(declared.get("default") or min(PLATFORM_CONTEXT_DEFAULT, limit_max))
    except (TypeError, ValueError) as exc:
        raise RegistryError(f"{model}: context values must be integers") from exc
    if limit_max <= 0:
        raise RegistryError(f"{model}: context.max must be positive")
    if limit_default > limit_max:
        raise RegistryError(f"{model}: context.default {limit_default} exceeds max {limit_max}")
    return {"default": limit_default, "max": limit_max}


def assert_fits(model: str, prompt_tokens: int, max_tokens: int) -> int:
    """Return the max_tokens that fits, or raise if the prompt alone is too big.

    Callers pass their best estimate of the prompt size; the engine remains the
    final authority, this check exists so the platform fails before it spends a
    prefill on a request that cannot succeed.
    """
    limits = context_limits(model)
    if prompt_tokens >= limits["max"]:
        raise RegistryError(
            f"context_exceeds_model_limit: prompt {prompt_tokens} tokens, "
            f"model {model} allows {limits['max']}")
    room = limits["max"] - prompt_tokens
    if room < 64:
        raise RegistryError(
            f"context_exceeds_model_limit: only {room} tokens left for the answer, "
            f"model {model} allows {limits['max']}")
    return int(min(max_tokens, room))


# ---------------------------------------------------------------- paths

def _expand(value: str | None) -> str | None:
    if not value:
        return None
    return str(Path(value).expanduser())


def base_for(model: str) -> str:
    """URL to send requests to. External backends are used as declared."""
    prof = _merged(catalog(), model)
    if prof["backend"] == "external":
        base = prof.get("base")
        if not base:
            raise RegistryError(f"profile {model} has no base")
        return str(base).rstrip("/")
    return f"http://127.0.0.1:{int(prof['port'])}"


def token_for(model: str) -> str:
    prof = _merged(catalog(), model)
    env_name = prof.get("token_env")
    return os.environ.get(env_name, "") if env_name else ""


# ---------------------------------------------------------------- state

def _state() -> dict:
    data = _read_json(STATE, {"running": {}})
    running = data.get("running")
    if not isinstance(running, dict):
        data["running"] = {}
    return data


def _proc_stat_tail(pid: int, proc_root: str = "/proc") -> str | None:
    """Substring of /proc/<pid>/stat after the closing ')' of comm."""
    try:
        raw = Path(f"{proc_root}/{int(pid)}/stat").read_text(encoding="utf-8", errors="replace")
        return raw[raw.rindex(")") + 2:]
    except (OSError, ValueError, IndexError):
        return None


def _proc_state(pid: int, proc_root: str = "/proc") -> str | None:
    """Process state letter from procfs: 'Z' is a zombie, None when unreadable."""
    tail = _proc_stat_tail(pid, proc_root)
    return tail[0] if tail else None


def _reap(pid: int) -> None:
    """Collect our own dead child, if it is one. Harmless otherwise."""
    if os.name == "nt" or not hasattr(os, "waitpid"):
        return
    try:
        os.waitpid(int(pid), os.WNOHANG)
    except (ChildProcessError, OSError):
        pass


def _proc_starttime(pid: int, proc_root: str = "/proc") -> int | None:
    """Field 22 of /proc/<pid>/stat: start time in clock ticks since boot."""
    tail = _proc_stat_tail(pid, proc_root)
    if not tail:
        return None
    try:
        return int(tail.split()[19])  # state is field 3, starttime is field 22
    except (ValueError, IndexError):
        return None


def _win_creation_time(pid: int) -> int | None:
    """Windows process creation time as a 64-bit FILETIME."""
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                                         ctypes.POINTER(wintypes.FILETIME),
                                         ctypes.POINTER(wintypes.FILETIME),
                                         ctypes.POINTER(wintypes.FILETIME)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                        ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def _identity(pid: int) -> dict | None:
    """A value that distinguishes this process from a later process with the same pid."""
    start = _win_creation_time(pid) if os.name == "nt" else _proc_starttime(pid)
    return {"start": start} if start else None


def _same_process(pid: int, identity: dict | None) -> bool:
    """Fail closed: no stored identity, or an unreadable current one, means no signal."""
    if not isinstance(identity, dict) or not identity.get("start"):
        return False
    current = _identity(pid)
    return bool(current) and current["start"] == identity["start"]


def _alive_posix(pid: int) -> bool:
    if _proc_state(pid) == "Z":  # zombie: dead already, reap if not owned by active boot wait
        with _BOOT_PIDS_LOCK:
            managed = int(pid) in _MANAGED_BOOT_PIDS
        if not managed:
            _reap(pid)
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _alive_windows(pid: int) -> bool:
    """Windows has no signal 0: os.kill(pid, 0) terminates the process.

    Ask the kernel for the exit code instead of probing with a signal.
    """
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    ERROR_ACCESS_DENIED = 5

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        # access denied means the pid exists but belongs to another account
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _alive(pid: int, platform: str | None = None) -> bool:
    """Is this pid running? Never uses signal 0 where that would kill it."""
    if not pid:
        return False
    if (platform or os.name) == "nt":
        return _alive_windows(int(pid))
    return _alive_posix(int(pid))


def _spawn_kwargs(platform: str | None = None) -> dict:
    """Process-group isolation: setsid on posix, process group on windows."""
    if (platform or os.name) == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        return {"creationflags": flags} if flags else {}
    return {"start_new_session": True}


def _prune(data: dict) -> dict:
    """Drop records of processes that are already gone."""
    live = {mid: rec for mid, rec in data["running"].items()
            if isinstance(rec, dict) and _alive(int(rec.get("pid") or 0))}
    data["running"] = live
    return data


def running() -> dict[str, dict]:
    with _lock():
        raw_state = _state()
        before = set(raw_state["running"])
        data = _prune(raw_state)
        if set(data["running"]) != before:
            _write_json(STATE, data)
    return dict(data["running"])


# ---------------------------------------------------------------- gpu

def _parse_gpu_int(raw: str, *, required: bool = False) -> int | None:
    tok = (raw or "").strip()
    if not tok or tok.lower() in ("[n/a]", "n/a", "not supported", "[not supported]"):
        return None if required else 0
    try:
        val = float(tok)
        if not math.isfinite(val):
            return None if required else 0
        return int(round(val))
    except (ValueError, OverflowError):
        return None if required else 0


def gpus() -> list[dict]:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total,"
                             "utilization.gpu,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=6,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return []
    rows: list[dict] = []
    for line in out.splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) != 6:
            continue
        idx = _parse_gpu_int(p[0], required=True)
        total = _parse_gpu_int(p[3], required=True)
        if idx is None or total is None:
            continue
        rows.append({
            "index": idx,
            "name": p[1],
            "used_mib": _parse_gpu_int(p[2], required=False) or 0,
            "total_mib": total,
            "util": _parse_gpu_int(p[4], required=False) or 0,
            "temp": _parse_gpu_int(p[5], required=False) or 0,
        })
    return rows


def _vram_check(prof: dict) -> dict:
    """Is there memory for this profile? Unknown data - fail open, engine will tell."""
    need = int(prof.get("vram_mib") or 0)
    if not need:
        return {"ok": True, "checked": False}
    cards = {g["index"]: g for g in gpus()}
    if not cards:
        return {"ok": True, "checked": False}
    reserve = int(catalog()["policy"].get("reserve_mib") or 0)
    for gid in prof["gpus"]:
        card = cards.get(int(gid))
        if card is None:
            return {"ok": False, "checked": True,
                    "error": f"no GPU {gid}: {sorted(cards)}"}
        free = card["total_mib"] - card["used_mib"]
        if free + reserve < need:
            return {"ok": False, "checked": True,
                    "error": f"GPU {gid}: {free} MiB free, {need} MiB needed"}
    return {"ok": True, "checked": True}


# ---------------------------------------------------------------- process

def _http_ok(url: str, token: str = "", timeout: float = 3.0) -> bool:
    """Health probe without dependencies: stdlib only, no redirects, proxy bypassed on local hosts."""
    import urllib.error
    import urllib.request

    class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
            return None

    req = urllib.request.Request(url)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    handlers: list[Any] = [_NoRedirectHandler()]
    if _is_local_url(url):
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return 200 <= int(getattr(resp, "status", 0) or 0) < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _health(port: int, timeout: float = 3.0) -> bool:
    import urllib.error
    import urllib.request

    url = f"http://127.0.0.1:{int(port)}/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url), timeout=timeout) as resp:
            code = int(getattr(resp, "status", 0) or 0)
            if not (200 <= code < 400):
                return False
            raw = resp.read(4096)
    except (urllib.error.URLError, OSError, ValueError):
        return False
    if raw:
        try:
            data = json.loads(raw.decode("utf-8", errors="ignore"))
        except ValueError:
            return True
        if isinstance(data, dict):
            if data.get("loaded") is False:
                return False
            if str(data.get("status", "")).lower() == "loading":
                return False
    return True


def online(model: str) -> bool:
    prof = _merged(catalog(), model)
    if prof["backend"] == "external":
        base = str(prof.get("base") or "")
        if not base:
            return False
        health_path = str(prof.get("health_path") or "/v1/models")
        if not health_path.startswith("/"):
            health_path = "/" + health_path
        return _http_ok(f"{base.rstrip('/')}{health_path}", token_for(model))
    raw_port = prof.get("port")
    if not raw_port:
        return False
    return _health(int(raw_port))


def _cmd_command(prof: dict) -> list[str]:
    """Arbitrary local OpenAI server command (e.g. Maya or Strata Python serve scripts)."""
    binary = str(_expand(prof.get("bin")) or "")
    if not binary or not (Path(binary).is_file() or shutil.which(binary)):
        raise RegistryError(f"no command binary: {binary}")
    path = _expand(prof.get("model_path"))
    if path and not Path(path).exists():
        raise RegistryError(f"model missing: {path}")
    extra = prof.get("args") or []
    return [binary, *(str(a) for a in extra)] if isinstance(extra, list) else [binary]


def _cmd(prof: dict) -> list[str]:
    if prof["backend"] == "seppia":
        return _cmd_seppia(prof)
    if prof["backend"] == "vllm":
        return _cmd_vllm(prof)
    if prof["backend"] == "command":
        return _cmd_command(prof)
    if prof["backend"] != "llamacpp":
        raise RegistryError("an external backend is not started locally")
    path = _expand(prof.get("model_path"))
    if not path:
        raise RegistryError(f"{prof['id']} has no model_path")
    if not Path(path).is_file():
        raise RegistryError(f"model file missing: {path}")
    cmd = [str(_expand(prof.get("bin")) or LLAMA)]
    if prof.get("subcmd"):  # newer llama.cpp layout: `llama serve ...`
        cmd.append(str(prof["subcmd"]))
    cmd += ["--model", path, "--host", "127.0.0.1", "--port", str(int(prof["port"]))]
    ngl = prof.get("n_gpu_layers")
    if ngl is not None:  # null = let the engine pick layers itself
        cmd += ["-ngl", str(int(ngl))]
    if prof.get("n_ctx"):
        cmd += ["-c", str(int(prof["n_ctx"]))]
    if prof.get("mmproj"):
        mm = _expand(prof["mmproj"])
        if mm and Path(mm).is_file():
            cmd += ["--mmproj", mm]
    split = prof.get("tensor_split")
    if split:
        cmd += ["--tensor-split", str(split)]
    if prof.get("kv_offload") is False:  # KV stays in RAM - the long-context mode
        cmd += ["--no-kv-offload"]
    extra = prof.get("args") or []
    if isinstance(extra, list):
        cmd += [str(a) for a in extra]
    return cmd


def _cmd_seppia(prof: dict) -> list[str]:
    """seppia: serve [MODEL], drafter, Vision projector, KV quant, host-side engram.

    The rig's working 512K command shape (from `bin/seppia-brain.sh`) is:

        seppia serve /srv/models/weights/coding/Qwen4-35B-A3B-UD-IQ4_XS/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf \\
          --drafter dflash2 --drafter-path /srv/models/weights/coding/dflash2-radix \\
          --vision /srv/models/weights/coding/Qwen4-35B-A3B-UD-IQ4_XS/mmproj-BF16.gguf \\
          --quant kv=seal2,vision=int8 --embed-host --ctx 524288 \\
          --model-id qwen4-35b-a3b --host 127.0.0.1 --port 8003

    `MODEL` is a positional argument (`.gguf` file or Safetensors dir). When omitted,
    seppia loads from `cwd`; `--vision PATH` enables the single-GPU Vision tower
    in Pinned Host RAM when the mmproj sidecar exists.
    """
    binary = str(_expand(prof.get("bin")) or SEPPIA)
    if not (Path(binary).is_file() or shutil.which(binary)):
        raise RegistryError(f"no seppia binary: {binary} (MIYORI_SEPPIA_BIN)")
    cmd = [binary, "serve"]
    path = _expand(prof.get("model_path"))
    if path:
        cmd.append(path)
    drafter = prof.get("drafter")
    if drafter:
        cmd += ["--drafter", str(drafter)]
    drafter_path = _expand(prof.get("drafter_path"))
    if drafter_path:
        cmd += ["--drafter-path", drafter_path]
    mm = _expand(prof.get("mmproj"))
    has_mm = bool(mm) and Path(mm).is_file()
    if has_mm:
        cmd += ["--vision", str(mm)]
    kv = prof.get("kv_quant")
    vq = prof.get("vision_quant")
    if kv and vq and has_mm:
        cmd += ["--quant", f"kv={kv},vision={vq}"]
    elif kv:
        cmd += ["--quant", f"kv={kv}"]
    elif vq and has_mm:
        cmd += ["--quant", f"vision={vq}"]
    if prof.get("embed_host"):
        cmd += ["--embed-host"]
    if prof.get("no_kv_grow"):
        cmd += ["--no-kv-grow"]
    if prof.get("n_ctx"):
        cmd += ["--ctx", str(int(prof["n_ctx"]))]
    alias = prof.get("alias") or prof.get("served_name")
    if alias:
        cmd += ["--model-id", str(alias)]
    cmd += ["--host", "127.0.0.1", "--port", str(int(prof["port"]))]
    extra = prof.get("args") or []
    if isinstance(extra, list):
        cmd += [str(a) for a in extra]
    return cmd


def _binary_for(prof: dict) -> tuple[str, str, str]:
    """(path, env var name, short name) for the backend's launcher."""
    if prof["backend"] == "seppia":
        return str(_expand(prof.get("bin")) or SEPPIA), "MIYORI_SEPPIA_BIN", "seppia"
    if prof["backend"] == "vllm":
        return str(_expand(prof.get("bin")) or VLLM), "MIYORI_VLLM_BIN", "vllm"
    if prof["backend"] == "command":
        binary = str(_expand(prof.get("bin")) or "")
        return binary, "bin", (Path(binary).name or "command")
    return str(_expand(prof.get("bin")) or LLAMA), "MIYORI_LLAMA_BIN", Path(LLAMA).name


def _cmd_vllm(prof: dict) -> list[str]:
    """vLLM: weights, served name, context, VRAM utilisation, optional API key."""
    path = _expand(prof.get("model_path"))
    if not path:
        raise RegistryError(f"{prof['id']} has no model_path")
    p = Path(path)
    if not (p.is_dir() or p.is_file()):
        raise RegistryError(f"model missing: {path}")
    vllm_bin = str(_expand(prof.get("bin")) or VLLM)
    if not (Path(vllm_bin).is_file() or shutil.which(vllm_bin)):
        raise RegistryError(f"no vllm binary: {vllm_bin} (MIYORI_VLLM_BIN)")
    cmd = [vllm_bin, "serve", path]
    alias = prof.get("alias") or prof.get("served_name") or prof["id"]
    cmd += ["--served-model-name", str(alias),
            "--host", "127.0.0.1", "--port", str(int(prof["port"]))]
    if prof.get("chat_template"):
        ct = _expand(prof["chat_template"])
        if ct:
            cmd += ["--chat-template", ct]
    if prof.get("n_ctx"):
        cmd += ["--max-model-len", str(int(prof["n_ctx"]))]
    if prof.get("gpu_util"):
        cmd += ["--gpu-memory-utilization", str(float(prof["gpu_util"]))]
    if prof.get("max_num_seqs"):
        cmd += ["--max-num-seqs", str(int(prof["max_num_seqs"]))]
    token = token_for(prof["id"])
    if token:
        cmd += ["--api-key", token]
    extra = prof.get("args") or []
    if isinstance(extra, list):
        cmd += [str(a) for a in extra]
    return cmd


def _logfile(model: str) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", model).strip("-") or "model"
    return LOG_DIR / f"model-{slug}.log"


def _systemd_env(prof: dict) -> dict[str, str]:
    """Return environment for systemctl, ensuring XDG_RUNTIME_DIR for user units."""
    env = os.environ.copy()
    if os.name != "nt":
        scope = str(prof.get("systemd_scope") or "user").strip().lower()
        if scope != "system" and "XDG_RUNTIME_DIR" not in env:
            uid_dir = f"/run/user/{os.getuid()}"
            if Path(uid_dir).is_dir():
                env["XDG_RUNTIME_DIR"] = uid_dir
    return env


def _systemd_cmd(prof: dict, action: str) -> list[str] | None:
    """Return systemctl command for a profile with systemd_unit on POSIX, else None."""
    if os.name == "nt":
        return None
    unit = str(prof.get("systemd_unit") or "").strip()
    if not unit:
        return None
    scope = str(prof.get("systemd_scope") or "user").strip().lower()
    if scope == "system":
        return ["systemctl", action, unit]
    return ["systemctl", "--user", action, unit]


def _systemd_unit_active(prof: dict) -> bool:
    """Return True if a systemd-managed model unit is active, activating, or reloading."""
    cmd = _systemd_cmd(prof, "is-active")
    if not cmd:
        return False
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            env=_systemd_env(prof),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    state = (res.stdout or "").strip().lower()
    return state in ("active", "activating", "reloading")


def _mark_running_state(model: str, expected_pid: int, new_state: str) -> None:
    with _lock():
        data = _prune(_state())
        rec = data["running"].get(model)
        if isinstance(rec, dict) and int(rec.get("pid") or 0) == int(expected_pid):
            rec["state"] = new_state
            _write_json(STATE, data)


def _wait_for_existing_boot(model: str, pid: int, port: int, log: Path, budget: float) -> dict:
    deadline = time.time() + budget
    while time.time() < deadline:
        if _health(port):
            _mark_running_state(model, pid, "running")
            return {"ok": True, "pid": pid, "cached": True}
        if not _alive(pid):
            _forget_pid(model, pid)
            raise RegistryError(f"{model} died while loading (pid {pid}). Log {log}:\n{_tail(log)}")
        time.sleep(0.25)
    raise RegistryError(f"{model}: not up after {budget:g}s, log {log}:\n{_tail(log)}")


def launch(model: str, evict: bool | None = None, wait: bool = True) -> dict:
    """Start a model. Returns {ok, base, port, gpus, pid, evicted}."""
    cat = catalog()
    prof = _merged(cat, model)
    if prof["backend"] == "external":
        return {"ok": online(model), "model": model, "external": True,
                "base": base_for(model), "error": "" if online(model) else "external backend is silent"}
    _check_excluded_gpus(
        model,
        list(prof.get("gpus") or []) + _env_cuda_gpu_ids(prof.get("env")),
        cat,
    )

    if evict is None:
        evict = bool(cat["policy"].get("evict", True))

    port = int(prof["port"])
    raw_bt = cat["policy"].get("boot_timeout")
    budget = max(0.05, float(BOOT_TIMEOUT if raw_bt is None else raw_bt))
    sys_start = _systemd_cmd(prof, "start")

    existing_boot: tuple[int, Path] | None = None
    started_systemd = False
    proc: subprocess.Popen[Any] | None = None
    evicted: list[str] = []
    gpu_ids = prof["gpus"]
    log = _logfile(model)

    with _switch_lock():
        rec = running().get(model)
        if (rec or sys_start) and _health(port):
            if rec and rec.get("pid"):
                _mark_running_state(model, int(rec["pid"]), "running")
            return {"ok": True, "model": model, "base": base_for(model), "port": port,
                    "gpus": prof["gpus"], "pid": (rec or {}).get("pid"), "evicted": [], "cached": True}

        if rec and rec.get("pid") and _alive(int(rec["pid"])):
            rec_pid = int(rec["pid"])
            if not _same_process(rec_pid, rec.get("identity")):
                _forget_pid(model, rec_pid)
                rec = None
            elif rec.get("state") == "wedged":
                if _terminate(rec_pid):
                    _forget_pid(model, rec_pid)
                    rec = None
                else:
                    raise RegistryError(
                        f"{model}: previous process {rec_pid} is wedged and could not be terminated"
                    )

        if rec and rec.get("pid") and _alive(int(rec["pid"])):
            existing_pid = int(rec["pid"])
            existing_log = Path(str(rec.get("log") or log))
            if not wait:
                return {"ok": True, "model": model, "base": base_for(model), "port": port,
                        "gpus": prof["gpus"], "pid": existing_pid, "evicted": [], "loading": True, "cached": True}
            existing_boot = (existing_pid, existing_log)
        else:
            if not sys_start:
                binary, bin_env, bin_name = _binary_for(prof)
                if not Path(binary).is_file() and not shutil.which(binary):
                    raise RegistryError(f"missing {bin_name}: {binary} ({bin_env})")

            # Evict the neighbours on the same cards or port before measuring free VRAM:
            # otherwise the switch fails on memory that eviction is about to release.
            if evict:
                want_gpus = {int(g) for g in prof["gpus"]}
                candidates = set(running().keys())
                for mid in cat["profiles"]:
                    if mid != model and mid not in candidates:
                        try:
                            mprof = _merged(cat, mid)
                        except RegistryError:
                            continue
                        if mprof.get("systemd_unit") and (online(mid) or _systemd_unit_active(mprof)):
                            candidates.add(mid)
                for other in sorted(candidates):
                    if other == model:
                        continue
                    try:
                        oprof = _merged(cat, other)
                    except RegistryError:
                        continue
                    clash = int(oprof.get("port") or -1) == port or \
                        bool(want_gpus & {int(g) for g in oprof.get("gpus") or []})
                    if clash:
                        ev_res = stop(other)
                        if not ev_res.get("ok"):
                            raise RegistryError(ev_res.get("error") or f"failed to evict {other}")
                        if ev_res.get("stopped"):
                            evicted.append(other)
                if evicted:
                    time.sleep(2.0)

            memory = _vram_check(prof)
            if not memory["ok"] and evicted:
                for _ in range(16):
                    time.sleep(0.5)
                    memory = _vram_check(prof)
                    if memory["ok"]:
                        break
            if not memory["ok"]:
                raise RegistryError(memory["error"] +
                                    (f" (evicted: {', '.join(evicted)})" if evicted else ""))

            if sys_start:
                try:
                    res = subprocess.run(sys_start, capture_output=True, text=True, timeout=30,
                                         env=_systemd_env(prof), check=False)
                except (OSError, subprocess.SubprocessError) as exc:
                    raise RegistryError(f"systemctl start failed for {model}: {exc}") from exc
                if res.returncode != 0:
                    detail = (res.stderr or res.stdout or "").strip()
                    raise RegistryError(f"systemctl start failed for {model}: {detail or res.returncode}")
                if not wait:
                    return {"ok": True, "model": model, "base": base_for(model), "port": port,
                            "gpus": prof["gpus"], "evicted": evicted, "loading": True}
                started_systemd = True
            else:
                cmd = _cmd(prof)
                env = os.environ.copy()
                if isinstance(prof.get("env"), dict):
                    for k, v in prof["env"].items():
                        env[str(k)] = str(_expand(str(v)) or v)
                for k in list(env):
                    if k != "CUDA_VISIBLE_DEVICES" and k.upper() == "CUDA_VISIBLE_DEVICES":
                        env.pop(k, None)
                if gpu_ids:
                    env["CUDA_VISIBLE_DEVICES"] = ",".join(str(int(g)) for g in gpu_ids)
                else:
                    env["CUDA_VISIBLE_DEVICES"] = ""
                env.setdefault("LLAMA_ARG_NO_WEBUI", "1")
                cwd = str(_expand(prof.get("cwd")) or ROOT)
                if not Path(cwd).is_dir():
                    raise RegistryError(f"{prof['id']}: working directory missing: {cwd}")
                with open(log, "ab") as fh:
                    fh.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {model} gpus={gpu_ids} "
                             f"port={port}\n{chr(10).join(cmd)}\n".encode())
                    fh.flush()
                    try:
                        proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT,
                                                stdin=subprocess.DEVNULL, env=env,
                                                cwd=cwd, **_spawn_kwargs())
                    except OSError as exc:
                        raise RegistryError(f"{binary} did not start: {exc}") from exc

                if wait:
                    with _BOOT_PIDS_LOCK:
                        _MANAGED_BOOT_PIDS.add(int(proc.pid))

                with _lock():
                    data = _prune(_state())
                    data["running"][model] = {"pid": proc.pid, "port": port,
                                              "gpus": [int(g) for g in gpu_ids],
                                              "started": time.time(), "log": str(log),
                                              "state": "booting",
                                              "identity": _identity(proc.pid)}
                    _write_json(STATE, data)

    if started_systemd:
        started_at = time.monotonic()
        deadline = time.time() + budget
        while time.time() < deadline:
            if _health(port):
                return {"ok": True, "model": model, "base": base_for(model), "port": port,
                        "gpus": gpu_ids, "evicted": evicted}
            if (time.monotonic() - started_at) >= 2.0 and not _systemd_unit_active(prof):
                raise RegistryError(
                    f"{model}: systemd unit {prof.get('systemd_unit', '')} exited before becoming healthy"
                )
            time.sleep(1.5)
        with contextlib.suppress(Exception):
            stop(model)
        raise RegistryError(f"{model}: systemd unit did not become healthy after {budget:g}s")

    if existing_boot is not None:
        ex_pid, ex_log = existing_boot
        _wait_for_existing_boot(model, ex_pid, port, ex_log, budget)
        return {"ok": True, "model": model, "base": base_for(model), "port": port,
                "gpus": gpu_ids, "pid": ex_pid, "evicted": [], "cached": True}

    assert proc is not None
    if not wait:
        return {"ok": True, "model": model, "base": base_for(model), "port": port,
                "gpus": gpu_ids, "pid": proc.pid, "evicted": evicted, "loading": True}

    try:
        deadline = time.time() + budget
        while time.time() < deadline:
            if proc.poll() is not None:
                tail = _tail(log)
                _forget_pid(model, proc.pid)
                raise RegistryError(f"{model} died while loading (code {proc.returncode}). "
                                    f"Log {log}:\n{tail}")
            if _health(port):
                _mark_running_state(model, proc.pid, "running")
                return {"ok": True, "model": model, "base": base_for(model), "port": port,
                        "gpus": gpu_ids, "pid": proc.pid, "evicted": evicted}
            time.sleep(1.5)
        if _terminate(proc.pid):
            _forget_pid(model, proc.pid)
            raise RegistryError(f"{model}: not up after {budget:g}s, log {log}:\n{_tail(log)}")
        _mark_running_state(model, proc.pid, "wedged")
        raise RegistryError(
            f"{model}: not up after {budget:g}s and pid {proc.pid} did not terminate (marked wedged), log {log}:\n{_tail(log)}"
        )
    finally:
        with _BOOT_PIDS_LOCK:
            _MANAGED_BOOT_PIDS.discard(int(proc.pid))


def _forget(model: str, expected_pid: int | None = None) -> None:
    with _lock():
        data = _prune(_state())
        rec = data["running"].get(model)
        if expected_pid is not None and isinstance(rec, dict):
            if int(rec.get("pid") or 0) != int(expected_pid):
                return
        data["running"].pop(model, None)
        _write_json(STATE, data)


def _forget_pid(model: str, expected_pid: int) -> None:
    try:
        _forget(model, expected_pid=expected_pid)
    except TypeError:
        _forget(model)


def _tail(log: Path, limit: int = 1200) -> str:
    try:
        body = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return body[-limit:]


def _terminate_posix(pid: int, timeout: float) -> bool:
    """SIGTERM the group, then SIGKILL if it is still there."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(os.getpgid(pid), sig)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        wait = timeout if sig == signal.SIGTERM else max(5.0, timeout / 4)
        deadline = time.time() + wait
        while time.time() < deadline and _alive(pid, "posix"):
            time.sleep(0.2)
        _reap(pid)
        if not _alive(pid, "posix"):
            return True
    return not _alive(pid, "posix")


def _terminate_windows(pid: int, timeout: float) -> bool:
    """Windows has no SIGTERM: taskkill the tree, then confirm it is gone."""
    try:
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                       capture_output=True, timeout=max(5.0, timeout))
    except (OSError, subprocess.SubprocessError):
        return False
    deadline = time.time() + max(3.0, timeout / 4)
    while time.time() < deadline and _alive(pid, "nt"):
        time.sleep(0.2)
    return not _alive(pid, "nt")


def _terminate(pid: int, timeout: float | None = None,
               platform: str | None = None) -> bool:
    """Stop a process tree portably. Returns True when the pid is gone."""
    budget = float(STOP_TIMEOUT if timeout is None else timeout)
    if (platform or os.name) == "nt":
        return _terminate_windows(int(pid), budget)
    return _terminate_posix(int(pid), budget)


def stop(model: str) -> dict:
    """Stop a model, but only if the recorded pid still is that process.

    Identity is the process start time captured at launch. A pid that now
    belongs to something else is never signalled: the record is dropped and the
    call reports an error. The verification-to-signal window cannot be closed
    for a process-group signal, so this narrows the race instead of eliminating
    it; when identity cannot be read, the call refuses rather than guessing.
    """
    with _switch_lock():
        try:
            prof = _merged(catalog(), model)
        except RegistryError:
            prof = {}
        sys_stop = _systemd_cmd(prof, "stop") if prof else None
        if sys_stop:
            port = int(prof.get("port") or 0)
            was_up = (_health(port) if port else False) or _systemd_unit_active(prof)
            try:
                res = subprocess.run(sys_stop, capture_output=True, text=True, timeout=20,
                                     env=_systemd_env(prof), check=False)
            except (OSError, subprocess.SubprocessError) as exc:
                return {"ok": False, "model": model, "stopped": False, "error": str(exc)}
            if res.returncode != 0:
                detail = (res.stderr or res.stdout or "").strip()
                return {"ok": False, "model": model, "stopped": False, "error": detail or f"exit {res.returncode}"}
            deadline = time.time() + 10.0
            while time.time() < deadline and ((port and _health(port)) or _systemd_unit_active(prof)):
                time.sleep(0.25)
            if (port and _health(port)) or _systemd_unit_active(prof):
                return {
                    "ok": False,
                    "model": model,
                    "stopped": False,
                    "error": f"systemd unit {prof.get('systemd_unit', '')} did not stop within timeout",
                }
            _forget(model)
            return {"ok": True, "model": model, "stopped": was_up, "systemd_unit": prof.get("systemd_unit", "")}

        rec = running().get(model)
        if not rec:
            _forget(model)
            return {"ok": True, "model": model, "stopped": False}
        pid = int(rec.get("pid") or 0)
        if not _alive(pid):
            _forget_pid(model, pid)
            return {"ok": True, "model": model, "stopped": False}
        if not _same_process(pid, rec.get("identity")):
            _forget_pid(model, pid)
            return {"ok": False, "model": model, "stopped": False,
                    "error": "refusing to stop: the recorded pid no longer belongs to this model"}
        if not _terminate(pid):
            _mark_running_state(model, pid, "wedged")
            return {"ok": False, "model": model, "stopped": False, "pid": pid,
                    "error": f"process {pid} did not exit within timeout"}
        _forget_pid(model, pid)
        return {"ok": True, "model": model, "stopped": True, "pid": pid}


def restart(model: str) -> dict:
    """Stop and start again: applies edited profile fields to the live process."""
    res = stop(model)
    if not res.get("ok"):
        raise RegistryError(res.get("error") or f"failed to stop {model}")
    return launch(model)


def switch(role: str, model: str, start: bool = True) -> dict:
    """Bind a role to a model and, by default, start it on its cards."""
    if not role or not model:
        raise RegistryError("role and model are required")
    cat = catalog()
    prof = _merged(cat, model)
    out: dict[str, Any] = {"ok": True, "role": role, "model": model, "base": base_for(model),
                           "gpus": prof["gpus"], "port": prof.get("port")}
    if start:
        # Start the model before persisting the role so a failed launch leaves the prior role intact.
        launch_res = launch(model)
        with _switch_lock():
            set_role(role, model)
        out.update(launch_res)
        out["role"] = role
        return out
    with _switch_lock():
        set_role(role, model)
    return out


def status() -> dict:
    cat = catalog()
    live = running()
    merged_items: list[tuple[str, dict[str, Any]]] = []
    for mid in cat["profiles"]:
        try:
            merged_items.append((mid, _merged(cat, mid)))
        except RegistryError:
            continue

    def _probe_profile(item: tuple[str, dict[str, Any]]) -> tuple[str, bool, bool]:
        mid, prof = item
        is_on = online(mid)
        is_sys_active = bool(prof.get("systemd_unit")) and _systemd_unit_active(prof)
        return mid, is_on, is_sys_active

    probed: dict[str, tuple[bool, bool]] = {}
    if len(merged_items) <= 1:
        for item in merged_items:
            mid, is_on, is_sys = _probe_profile(item)
            probed[mid] = (is_on, is_sys)
    else:
        workers = min(8, len(merged_items))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for mid, is_on, is_sys in pool.map(_probe_profile, merged_items):
                probed[mid] = (is_on, is_sys)

    cards = []
    for mid, prof in merged_items:
        rec = live.get(mid) or {}
        is_on, is_sys_active = probed.get(mid, (False, False))
        backend = prof["backend"]
        path = _expand(prof.get("model_path"))
        path_ok = (backend == "command" and not path) or (
            bool(path) and (Path(path).is_file() or
                            (backend in ("vllm", "seppia", "command") and Path(path).is_dir()))
        )
        try:
            context = context_limits(mid)
            context_error = None
        except RegistryError as exc:
            context = {"default": PLATFORM_CONTEXT_DEFAULT, "max": PLATFORM_CONTEXT_DEFAULT}
            context_error = str(exc)
        card = {
            "id": mid,
            "label": prof["label"],
            "backend": backend,
            "gpus": prof.get("gpus") or [],
            "port": prof.get("port"),
            "model_path": path,
            "cwd": _expand(prof.get("cwd")),
            "mmproj": _expand(prof.get("mmproj")),
            "kv_quant": prof.get("kv_quant"),
            "vision_quant": prof.get("vision_quant"),
            "drafter": prof.get("drafter"),
            "model_exists": path_ok,
            "n_ctx": prof.get("n_ctx"),
            "n_gpu_layers": prof.get("n_gpu_layers"),
            "vram_mib": prof.get("vram_mib"),
            "tensor_split": prof.get("tensor_split"),
            "kv_offload": prof.get("kv_offload", True),
            "args": prof.get("args") or [],
            "autostart": bool(prof.get("autostart")),
            "subcmd": prof.get("subcmd"),
            "bin": _binary_for(prof)[0],
            "token_env": prof.get("token_env"),
            "gpu_util": prof.get("gpu_util"),
            "alias": prof.get("alias") or prof.get("served_name"),
            "note": prof.get("note", ""),
            "group": str(prof.get("group") or ""),
            "badge": str(prof.get("badge") or ""),
            "recommended": bool(prof.get("recommended", False)),
            "systemd_unit": str(prof.get("systemd_unit") or ""),
            "thinking_mode": infer_thinking_mode(mid, prof),
            "context": context,
            "context_error": context_error,
            "roles": [r for r, m in cat["roles"].items() if m == mid],
            "running": bool(rec) or is_sys_active,
            "state": rec.get("state") or ("running" if is_sys_active else None),
            "pid": rec.get("pid"),
            "base": base_for(mid) if (prof.get("base") or prof.get("port")) else None,
            "online": is_on,
            "startable": backend in ("llamacpp", "vllm", "seppia", "command"),
        }
        cards.append(card)
    return {"roles": cat["roles"], "models": cards, "gpu": gpus(),
            "excluded_gpus": sorted(excluded_gpus(cat)),
            "policy": cat["policy"], "llama": LLAMA,
            "platform_context": PLATFORM_CONTEXT_DEFAULT,
            "llama_found": bool(Path(LLAMA).is_file() or shutil.which(LLAMA))}


def _loopback_port_for_profile(prof: dict) -> int | None:
    if prof["backend"] == "external":
        base = str(prof.get("base") or "").strip()
        if base:
            try:
                parsed = urlsplit(base)
                host = (parsed.hostname or "").strip().lower()
                if host in ("127.0.0.1", "localhost", "::1"):
                    if parsed.port:
                        return int(parsed.port)
                    return 443 if parsed.scheme.lower() == "https" else 80
            except ValueError:
                pass
            return None
        raw_p = prof.get("port")
        return int(raw_p) if raw_p else None
    raw_p = prof.get("port")
    return int(raw_p) if raw_p else None


def switch_check() -> dict:
    """Catalog sanity check for the CLI and diagnostics: files, ports, cards."""
    cat = catalog()
    problems: list[str] = []
    notes: list[str] = []
    blocked_gpus = excluded_gpus(cat)
    active_role_models = set(cat["roles"].values())
    seen_ports: dict[int, str] = {}
    seen_gpu: dict[int, str] = {}
    for mid in cat["profiles"]:
        prof = _merged(cat, mid)
        env_gpus = set(_env_cuda_gpu_ids(prof.get("env")))
        decl_gpus = {int(g) for g in (prof.get("gpus") or [])}
        is_active_or_auto = bool(prof.get("autostart")) or mid in active_role_models
        for g in sorted(env_gpus):
            if g in blocked_gpus:
                problems.append(f"{mid}: env CUDA_VISIBLE_DEVICES targets excluded GPU {g} (ADR-0009)")
        for g in sorted(decl_gpus - env_gpus):
            if g in blocked_gpus:
                if is_active_or_auto:
                    problems.append(f"{mid}: GPU {g} is excluded by policy (ADR-0009)")
                else:
                    notes.append(
                        f"{mid}: GPU {g} is excluded by policy (ADR-0009) - launch blocked unless MIYORI_EXCLUDED_GPUS allows it"
                    )
        lb_port = _loopback_port_for_profile(prof)
        if lb_port is not None:
            if lb_port in seen_ports:
                problems.append(f"port {lb_port}: {mid} and {seen_ports[lb_port]}")
            else:
                seen_ports[lb_port] = mid
        if prof["backend"] == "external":
            continue
        for g in prof["gpus"]:
            if int(g) in seen_gpu:
                notes.append(f"GPU {g} shared by {mid} and {seen_gpu[int(g)]} - they will evict each other")
            seen_gpu[int(g)] = mid
        path = _expand(prof.get("model_path"))
        p = Path(path) if path else None
        if prof["backend"] == "seppia":
            mm = _expand(prof.get("mmproj"))
            if mm and not Path(mm).is_file():
                notes.append(f"{mid}: mmproj missing at {mm} (native vision disabled until downloaded)")
        if prof["backend"] == "command":
            binary = str(_expand(prof.get("bin")) or "")
            if not binary or not (Path(binary).is_file() or shutil.which(binary)):
                problems.append(f"{mid}: binary missing at {binary or 'unset'}")
            if path:
                exists = p is not None and (p.is_file() or p.is_dir())
                if not exists:
                    problems.append(f"{mid}: model missing at {path}")
        elif prof["backend"] == "seppia" and not path:
            # seppia reads its weights from the directory it starts in.
            cwd = _expand(prof.get("cwd"))
            exists = bool(cwd) and Path(cwd).is_dir()
            if not exists:
                problems.append(f"{mid}: weights directory missing: {cwd or "unset"}.")
        else:
            exists = p is not None and (p.is_file() or (prof["backend"] in ("vllm", "seppia") and p.is_dir()))
            if not exists:
                problems.append(f"{mid}: model missing at {path}")
        try:
            context_limits(mid)
        except RegistryError as exc:
            problems.append(f"{mid}: {exc}")
    for role, model in cat["roles"].items():
        if model not in cat["profiles"]:
            problems.append(f"role {role} points at unknown model {model}")
    return {"ok": not problems, "problems": problems, "notes": notes}
