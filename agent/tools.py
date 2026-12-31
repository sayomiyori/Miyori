"""Tool belt for the Miyori agent daemon.

Every tool is local to the host: shell, filesystem, web, GPU, skills, MCP.
Relative paths resolve inside the workspace; absolute paths are used as given.
"""
from __future__ import annotations

import contextvars
import html
from html.parser import HTMLParser
import inspect
import json
import os
import re
import shlex
import subprocess
import urllib.parse
from pathlib import Path
from typing import Any, Callable

WORKSPACE = Path(os.environ.get("MIYORI_WORKSPACE", Path.home() / "miyori" / "workspace"))
MODEL_BASE = os.environ.get("MIYORI_MODEL_BASE", "http://127.0.0.1:8081")
SHELL_TIMEOUT = int(os.environ.get("MIYORI_SHELL_TIMEOUT", "180"))
MAX_OUT = int(os.environ.get("MIYORI_MAX_OUTPUT", "20000"))

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache"}
_VALID_SSH_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,127}$")
_PROJECT_CTX: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "miyori_project_ctx", default=None
)


def set_project_context(project: dict[str, Any] | None):
    return _PROJECT_CTX.set(project)


def reset_project_context(token: Any) -> None:
    _PROJECT_CTX.reset(token)


def validate_ssh_host(host: str) -> str:
    clean = (host or "").strip()
    if not clean or not _VALID_SSH_HOST.fullmatch(clean):
        raise ValueError("invalid SSH host (must match [A-Za-z0-9][A-Za-z0-9._@-]{0,127})")
    return clean


def default_project_workspace(name: str, owner: str = "", admin_user: str = "") -> Path:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (name or "").strip().lower()).strip("-")[:36] or "project"
    suffix = os.urandom(3).hex()
    owner_dir = owner.strip() if (owner and owner != admin_user) else "shared"
    target = (WORKSPACE / "projects" / owner_dir / f"{slug}-{suffix}").resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


def _active_local_root() -> Path:
    ctx = _PROJECT_CTX.get()
    if ctx:
        if ctx.get("kind") != "remote" and ctx.get("workspace_path"):
            return Path(str(ctx["workspace_path"])).expanduser()
        if ctx.get("_user_root"):
            return Path(str(ctx["_user_root"])).expanduser()
    return WORKSPACE


def _remote_ctx() -> tuple[str, str] | None:
    ctx = _PROJECT_CTX.get()
    if not ctx or ctx.get("kind") != "remote":
        return None
    host = (ctx.get("ssh_host") or "").strip()
    wpath = (ctx.get("workspace_path") or "").strip()
    if not host or not wpath:
        return None
    validate_ssh_host(host)
    return host, wpath


def _ssh_exec(host: str, script: str, input_text: str | None = None, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    validate_ssh_host(host)
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, script],
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        errors="replace",
    )


def browse_dirs(path: str = "", kind: str = "local", ssh_host: str = "") -> dict[str, Any]:
    eff_kind = "remote" if kind == "remote" else "local"
    if eff_kind == "remote":
        host = validate_ssh_host(ssh_host or "hardpro-llm")
        target = (path or "/home/hp_local_llm/miyori-workspaces").strip()
        py_script = (
            "import json, os, pathlib, sys; "
            "p = pathlib.Path(sys.argv[1]).expanduser(); "
            "p.mkdir(parents=True, exist_ok=True); "
            "cur = p.resolve(); "
            "dirs = sorted([{'name': d.name, 'path': str(d)} for d in cur.iterdir() if d.is_dir() and not d.name.startswith('.')], key=lambda x: x['name'].lower())[:120]; "
            "parent = str(cur.parent) if cur.parent != cur else ''; "
            "print(json.dumps({'ok': True, 'kind': 'remote', 'ssh_host': sys.argv[2], 'current': str(cur), 'parent': parent, 'dirs': dirs}))"
        )
        remote_cmd = f"python3 -c {shlex.quote(py_script)} {shlex.quote(target)} {shlex.quote(host)}"
        try:
            proc = _ssh_exec(host, remote_cmd, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "error": str(exc)}
        if proc.returncode != 0:
            return {"ok": False, "error": (proc.stderr or proc.stdout or f"ssh exit {proc.returncode}").strip()[:300]}
        try:
            return json.loads(proc.stdout.strip())
        except ValueError:
            return {"ok": False, "error": f"unexpected remote output: {proc.stdout[:200]}"}

    base_default = (WORKSPACE / "projects").resolve()
    base_default.mkdir(parents=True, exist_ok=True)
    cur = Path(path).expanduser().resolve() if (path or "").strip() else base_default
    if not cur.is_dir():
        return {"ok": False, "error": f"no such directory: {cur}"}
    dirs = []
    try:
        for d in sorted(cur.iterdir(), key=lambda x: x.name.lower()):
            if d.is_dir() and not d.name.startswith(".") and d.name not in SKIP_DIRS:
                dirs.append({"name": d.name, "path": str(d)})
            if len(dirs) >= 120:
                break
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    parent = str(cur.parent) if cur.parent != cur else ""
    return {"ok": True, "kind": "local", "current": str(cur), "parent": parent, "dirs": dirs}


def make_project_dir(path: str, kind: str = "local", ssh_host: str = "") -> dict[str, Any]:
    clean = (path or "").strip()
    if not clean:
        raise ValueError("empty directory path")
    eff_kind = "remote" if kind == "remote" else "local"
    if eff_kind == "remote":
        host = validate_ssh_host(ssh_host or "hardpro-llm")
        remote_cmd = f"mkdir -p -- {shlex.quote(clean)} && test -d {shlex.quote(clean)} && readlink -f {shlex.quote(clean)}"
        proc = _ssh_exec(host, remote_cmd, timeout=15)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or f"ssh mkdir failed ({proc.returncode})").strip()[:300])
        resolved = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else clean
        return {"ok": True, "kind": "remote", "ssh_host": host, "path": resolved}
    p = Path(clean).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "kind": "local", "path": str(p)}


def _clip(text: str) -> str:
    if len(text) <= MAX_OUT:
        return text
    return text[:MAX_OUT] + f"\n… truncated, {len(text)} characters total"


def _allowed_local_roots() -> list[Path] | None:
    ctx = _PROJECT_CTX.get()
    raw = (ctx or {}).get("_allowed_roots") if isinstance(ctx, dict) else None
    if not isinstance(raw, list) or not raw:
        return None
    return [Path(str(r)).expanduser().resolve() for r in raw]


def _resolve(path: str) -> Path:
    raw = (path or "").strip()
    p = Path(raw).expanduser()
    roots = _allowed_local_roots()
    if not p.is_absolute():
        norm_rel = raw.replace("\\", "/").lstrip("/")
        top_seg = norm_rel.split("/", 1)[0]
        if roots is not None and top_seg in ("users", "projects"):
            p = WORKSPACE.expanduser().resolve() / norm_rel
        else:
            p = _active_local_root() / p
    if roots is not None:
        resolved = p.resolve()
        if not any(resolved == r or resolved.is_relative_to(r) for r in roots):
            raise PermissionError(f"path outside member workspace sandbox: {path}")
        return resolved
    return p


def _resolve_remote_path(base_root: str, path: str) -> str:
    clean = (path or ".").strip() or "."
    if clean.startswith("/"):
        return clean
    if clean == ".":
        return base_root
    while clean.startswith("./"):
        clean = clean[2:]
    clean = clean.lstrip("/")
    if not clean or clean == ".":
        return base_root
    return f"{base_root.rstrip('/')}/{clean}"


_USABLE_BASH_CACHE: str | None = None
_USABLE_BASH_CHECKED = False


def _find_usable_bash() -> str | None:
    """Return a usable bash executable, skipping broken Windows System32/WindowsApps stubs."""
    global _USABLE_BASH_CACHE, _USABLE_BASH_CHECKED
    if _USABLE_BASH_CHECKED:
        return _USABLE_BASH_CACHE
    import shutil as _shutil

    cand = _shutil.which("bash")
    if os.name == "nt":
        low_cand = (cand or "").lower()
        needs_git_bash = (
            not cand
            or "system32" in low_cand
            or "sysnative" in low_cand
            or "windowsapps" in low_cand
        )
        if needs_git_bash:
            # Check Git Bash locations first; only accept System32/WindowsApps stub if a WSL distro works.
            for git_bash in (
                r"C:\Program Files\Git\bin\bash.exe",
                r"C:\Program Files\Git\usr\bin\bash.exe",
                r"C:\Program Files (x86)\Git\bin\bash.exe",
                r"C:\Program Files (x86)\Git\usr\bin\bash.exe",
            ):
                if Path(git_bash).is_file():
                    cand = git_bash
                    break
            else:
                if cand:
                    try:
                        probe = subprocess.run(
                            [cand, "-c", "true"],
                            capture_output=True,
                            text=True,
                            timeout=3,
                            check=False,
                        )
                        if probe.returncode != 0:
                            cand = None
                    except (OSError, subprocess.SubprocessError):
                        cand = None
    _USABLE_BASH_CACHE = cand
    _USABLE_BASH_CHECKED = True
    return cand


def shell(cmd: str, cwd: str | None = None, timeout: int | None = None) -> dict:
    """Run a shell command on the active local or remote workspace."""
    if _allowed_local_roots() is not None:
        return {"ok": False, "error": "host shell tool requires admin permission"}
    try:
        eff_timeout = max(1, min(600, int(SHELL_TIMEOUT if timeout is None else timeout)))
    except (TypeError, ValueError):
        eff_timeout = SHELL_TIMEOUT
    rc = _remote_ctx()
    if rc:
        host, rroot = rc
        rcwd = _resolve_remote_path(rroot, cwd) if cwd else rroot
        remote_cmd = f"mkdir -p -- {shlex.quote(rcwd)} && cd {shlex.quote(rcwd)} && {cmd}"
        try:
            proc = _ssh_exec(host, f"bash -lc {shlex.quote(remote_cmd)}", timeout=eff_timeout)
        except subprocess.TimeoutExpired as exc:
            return {"ok": False, "error": f"timeout {eff_timeout}s",
                    "stdout": _clip(exc.stdout or ""), "stderr": _clip(exc.stderr or "")}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": proc.returncode == 0, "exit": proc.returncode,
                "cwd": f"{host}:{rcwd}", "stdout": _clip(proc.stdout), "stderr": _clip(proc.stderr)}

    workdir = _resolve(cwd) if cwd else _active_local_root()
    workdir.mkdir(parents=True, exist_ok=True)
    bash_bin = _find_usable_bash() if os.name == "nt" else "bash"
    try:
        if bash_bin:
            run_env = None
            if os.name == "nt":
                run_env = os.environ.copy()
                run_env["CHERE_INVOKING"] = "1"
            proc = subprocess.run(
                [bash_bin, "-lc", cmd], cwd=str(workdir), capture_output=True,
                text=True, timeout=eff_timeout, errors="replace", env=run_env,
            )
        elif os.name == "nt":
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd], cwd=str(workdir),
                capture_output=True, text=True, timeout=eff_timeout, errors="replace",
            )
        else:
            return {"ok": False, "error": "bash not found"}
    except FileNotFoundError:
        if os.name == "nt":
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd], cwd=str(workdir),
                capture_output=True, text=True, timeout=eff_timeout, errors="replace",
            )
        else:
            return {"ok": False, "error": "bash not found"}
    except subprocess.TimeoutExpired as exc:
        return {"ok": False, "error": f"timeout {eff_timeout}s",
                "stdout": _clip(exc.stdout or ""), "stderr": _clip(exc.stderr or "")}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": proc.returncode == 0, "exit": proc.returncode,
            "cwd": str(workdir), "stdout": _clip(proc.stdout), "stderr": _clip(proc.stderr)}


_MAX_READ_FILE_BYTES = 16 * 1024 * 1024


def read_file(path: str, offset: int = 0, limit: int = 400) -> dict:
    eff_off = max(0, int(offset))
    eff_lim = max(0, int(limit))
    rc = _remote_ctx()
    if rc:
        host, rroot = rc
        rpath = _resolve_remote_path(rroot, path)
        py = (
            "import json, pathlib, sys\n"
            "p = pathlib.Path(sys.argv[1])\n"
            "off, lim, cap = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])\n"
            "if not p.is_file():\n"
            "  print(json.dumps({'ok': False, 'error': f'no such file: {p}'})); sys.exit(0)\n"
            "st_size = p.stat().st_size\n"
            "if st_size > cap:\n"
            "  print(json.dumps({'ok': False, 'error': f'file too large ({st_size} bytes, limit {cap})'})); sys.exit(0)\n"
            "with p.open('rb') as fh:\n"
            "  raw = fh.read(cap + 1)\n"
            "if len(raw) > cap:\n"
            "  print(json.dumps({'ok': False, 'error': f'file exceeded {cap} byte read limit'})); sys.exit(0)\n"
            "ls = raw.decode('utf-8', errors='replace').splitlines()\n"
            "print(json.dumps({'ok': True, 'path': str(p), 'total_lines': len(ls), "
            "'content': '\\n'.join(f'{off+i+1}: {ln}' for i, ln in enumerate(ls[off:off+lim]))}))"
        )
        proc = _ssh_exec(
            host,
            f"python3 -c {shlex.quote(py)} {shlex.quote(rpath)} {eff_off} {eff_lim} {_MAX_READ_FILE_BYTES}",
        )
        try:
            res = json.loads(proc.stdout.strip())
            if res.get("content"):
                res["content"] = _clip(res["content"])
            return res
        except ValueError:
            return {"ok": False, "error": (proc.stderr or proc.stdout or "remote read failed").strip()[:300]}

    p = _resolve(path)
    if not p.is_file():
        return {"ok": False, "error": f"no such file: {p}"}
    try:
        st_size = p.stat().st_size
        if st_size > _MAX_READ_FILE_BYTES:
            return {
                "ok": False,
                "error": f"file too large ({st_size} bytes, limit {_MAX_READ_FILE_BYTES})",
            }
        chunk_lines: list[str] = []
        total_lines = 0
        total_bytes = 0
        end_line = eff_off + eff_lim
        with p.open("rb") as fh:
            while True:
                raw_line = fh.readline(_MAX_READ_FILE_BYTES + 1)
                if not raw_line:
                    break
                total_bytes += len(raw_line)
                if len(raw_line) > _MAX_READ_FILE_BYTES or total_bytes > _MAX_READ_FILE_BYTES:
                    return {
                        "ok": False,
                        "error": f"file exceeded {_MAX_READ_FILE_BYTES} byte read limit",
                    }
                if eff_off <= total_lines < end_line:
                    text_line = raw_line.rstrip(b"\r\n").decode("utf-8", errors="replace")
                    chunk_lines.append(f"{total_lines + 1}: {text_line}")
                total_lines += 1
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    body = "\n".join(chunk_lines)
    return {"ok": True, "path": str(p), "total_lines": total_lines, "content": _clip(body)}


def write_file(path: str, content: str) -> dict:
    rc = _remote_ctx()
    if rc:
        host, rroot = rc
        rpath = _resolve_remote_path(rroot, path)
        py = (
            "import json, pathlib, sys; p = pathlib.Path(sys.argv[1]); "
            "data = sys.stdin.read(); p.parent.mkdir(parents=True, exist_ok=True); "
            "p.write_text(data, encoding='utf-8'); "
            "print(json.dumps({'ok': True, 'path': str(p), 'bytes': len(data.encode())}))"
        )
        proc = _ssh_exec(host, f"python3 -c {shlex.quote(py)} {shlex.quote(rpath)}", input_text=content)
        try:
            return json.loads(proc.stdout.strip())
        except ValueError:
            return {"ok": False, "error": (proc.stderr or proc.stdout or "remote write failed").strip()[:300]}

    p = _resolve(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "path": str(p), "bytes": len(content.encode())}


def edit_file(path: str, old: str, new: str, replace_all: bool = False) -> dict:
    rc = _remote_ctx()
    if rc:
        host, rroot = rc
        rpath = _resolve_remote_path(rroot, path)
        payload = json.dumps(
            {"old": old, "new": new, "replace_all": bool(replace_all), "max_bytes": _MAX_READ_FILE_BYTES},
            ensure_ascii=False,
        )
        py = (
            "import json, pathlib, sys\n"
            "p = pathlib.Path(sys.argv[1])\n"
            "req = json.loads(sys.stdin.read())\n"
            "max_b = int(req.get('max_bytes') or 16777216)\n"
            "if not p.is_file():\n"
            "  print(json.dumps({'ok': False, 'error': f'no such file: {p}'})); sys.exit(0)\n"
            "try:\n"
            "  with p.open('rb') as fh:\n"
            "    raw_b = fh.read(max_b + 1)\n"
            "  if len(raw_b) > max_b:\n"
            "    print(json.dumps({'ok': False, 'error': f'file exceeded {max_b} byte edit limit'})); sys.exit(0)\n"
            "  t = raw_b.decode('utf-8', errors='replace')\n"
            "except OSError as exc:\n"
            "  print(json.dumps({'ok': False, 'error': str(exc)})); sys.exit(0)\n"
            "o, n, ra = req['old'], req['new'], req['replace_all']\n"
            "if o not in t:\n"
            "  print(json.dumps({'ok': False, 'error': 'fragment not found'})); sys.exit(0)\n"
            "if (not ra) and t.count(o) > 1:\n"
            "  print(json.dumps({'ok': False, 'error': f'fragment occurs {t.count(o)} times'})); sys.exit(0)\n"
            "try:\n"
            "  p.write_text(t.replace(o, n, -1 if ra else 1), encoding='utf-8')\n"
            "except OSError as exc:\n"
            "  print(json.dumps({'ok': False, 'error': str(exc)})); sys.exit(0)\n"
            "print(json.dumps({'ok': True, 'path': str(p)}))"
        )
        proc = _ssh_exec(host, f"python3 -c {shlex.quote(py)} {shlex.quote(rpath)}", input_text=payload)
        try:
            return json.loads(proc.stdout.strip())
        except ValueError:
            return {"ok": False, "error": (proc.stderr or proc.stdout or "remote edit failed").strip()[:300]}

    p = _resolve(path)
    if not p.is_file():
        return {"ok": False, "error": f"no such file: {p}"}
    try:
        with p.open("rb") as fh:
            raw_b = fh.read(_MAX_READ_FILE_BYTES + 1)
        if len(raw_b) > _MAX_READ_FILE_BYTES:
            return {"ok": False, "error": f"file exceeded {_MAX_READ_FILE_BYTES} byte edit limit"}
        text = raw_b.decode("utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    if old not in text:
        return {"ok": False, "error": "fragment not found"}
    if not replace_all and text.count(old) > 1:
        return {"ok": False, "error": f"fragment occurs {text.count(old)} times"}
    try:
        p.write_text(text.replace(old, new, -1 if replace_all else 1), encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "path": str(p)}


def list_dir(path: str = ".", depth: int = 1) -> dict:
    rc = _remote_ctx()
    if rc:
        host, rroot = rc
        rpath = _resolve_remote_path(rroot, path)
        py = (
            "import json, os, pathlib, sys\n"
            "base = pathlib.Path(sys.argv[1]); depth = max(1, min(int(sys.argv[2]), 3))\n"
            "if not base.is_dir():\n"
            "  print(json.dumps({'ok': False, 'error': f'no such directory: {base}'})); sys.exit(0)\n"
            "out = []; skip = {'.git','node_modules','__pycache__','.venv','venv','.cache'}; rp = len(base.parts)\n"
            "for cur, dirs, files in os.walk(base):\n"
            "  dirs[:] = sorted(d for d in dirs if d not in skip)\n"
            "  rel = pathlib.Path(cur).parts[rp:]\n"
            "  if len(rel) >= depth: dirs[:] = []\n"
            "  for name in sorted(files)[:60]:\n"
            "    fp = pathlib.Path(cur)/name\n"
            "    try: sz = fp.stat().st_size\n"
            "    except OSError: sz = -1\n"
            "    out.append(f\"{'/'.join(rel + (name,))}\\t{sz}\")\n"
            "print(json.dumps({'ok': True, 'root': str(base), 'entries': '\\n'.join(out[:800])}))"
        )
        proc = _ssh_exec(host, f"python3 -c {shlex.quote(py)} {shlex.quote(rpath)} {int(depth)}")
        try:
            res = json.loads(proc.stdout.strip())
            if res.get("entries"):
                res["entries"] = _clip(res["entries"])
            return res
        except ValueError:
            return {"ok": False, "error": (proc.stderr or proc.stdout or "remote list failed").strip()[:300]}

    base = _resolve(path)
    if not base.is_dir():
        return {"ok": False, "error": f"no such directory: {base}"}
    depth = max(1, min(depth, 3))
    out: list[str] = []
    root_parts = len(base.parts)

    for cur, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        rel = Path(cur).parts[root_parts:]
        level = len(rel)
        if level >= depth:
            dirs[:] = []
        for name in sorted(files)[:60]:
            fp = Path(cur) / name
            try:
                size = fp.stat().st_size
            except OSError:
                size = -1
            out.append(f"{'/'.join(rel + (name,))}\t{size}")
        if len(out) > 800:
            out.append("… truncated")
            break
    return {"ok": True, "root": str(base), "entries": _clip("\n".join(out))}


_MAX_GREP_FILE_BYTES = 8 * 1024 * 1024


def _python_grep_fallback(pattern: str, base: Path, glob: str, limit: int) -> list[str]:
    import fnmatch

    try:
        rx = re.compile(pattern)
    except re.error:
        rx = re.compile(re.escape(pattern))
    hits: list[str] = []
    cap = max(1, int(limit or 120))
    try:
        base_res = base.resolve()
    except OSError:
        return hits
    allowed_roots = _allowed_local_roots()

    def _iter_files():
        if base.is_file():
            yield base
        elif base.is_dir():
            for cur, dirs, files in os.walk(base, followlinks=False):
                cur_path = Path(cur)
                dirs[:] = sorted(
                    d for d in dirs if d not in SKIP_DIRS and not (cur_path / d).is_symlink()
                )
                for fname in sorted(files):
                    if glob and glob != "*" and not fnmatch.fnmatch(fname, glob):
                        continue
                    yield cur_path / fname

    for fp in _iter_files():
        try:
            fp_res = fp.resolve()
        except OSError:
            continue
        if fp_res != base_res and not fp_res.is_relative_to(base_res):
            continue
        if allowed_roots is not None and not any(
            fp_res == r or fp_res.is_relative_to(r) for r in allowed_roots
        ):
            continue
        try:
            st = fp_res.stat()
            if not fp_res.is_file() or st.st_size > _MAX_GREP_FILE_BYTES:
                continue
            with fp_res.open("rb") as fh:
                head = fh.read(4096)
                if b"\x00" in head:
                    continue
                rem = _MAX_GREP_FILE_BYTES - len(head)
                raw = head + (fh.read(rem) if rem > 0 else b"")
        except OSError:
            continue
        for lineno, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
            if rx.search(line):
                hits.append(f"{fp}:{lineno}:{line}")
                if len(hits) >= cap:
                    return hits
    return hits


def grep(pattern: str, path: str = ".", glob: str = "*", limit: int = 120) -> dict:
    rc = _remote_ctx()
    if rc:
        host, rroot = rc
        rpath = _resolve_remote_path(rroot, path)
        cmd = f"rg -n --no-heading --color=never -g {shlex.quote(glob)} -m {int(limit)} -- {shlex.quote(pattern)} {shlex.quote(rpath)} || grep -rn --include {shlex.quote(glob)} -- {shlex.quote(pattern)} {shlex.quote(rpath)}"
        proc = _ssh_exec(host, cmd, timeout=60)
        lines = proc.stdout.splitlines()[:limit]
        return {"ok": True, "matches": len(lines), "content": _clip("\n".join(lines))}

    base = _resolve(path)
    args = ["rg", "-n", "--no-heading", "--color=never", "-g", glob,
            "-m", str(limit), "--", pattern, str(base)]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=60, errors="replace")
    except FileNotFoundError:
        try:
            args = ["grep", "-rn", "--include", glob, "--", pattern, str(base)]
            proc = subprocess.run(args, capture_output=True, text=True, timeout=60, errors="replace")
        except FileNotFoundError:
            lines = _python_grep_fallback(pattern, base, glob, limit)
            return {"ok": True, "matches": len(lines), "content": _clip("\n".join(lines))}
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "error": str(exc)}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc)}
    lines = proc.stdout.splitlines()[:limit]
    return {"ok": True, "matches": len(lines), "content": _clip("\n".join(lines))}


_HTTP_FETCH_MAX_CHARS = 100_000
_HTTP_FETCH_MAX_BYTES = 1_048_576


class _HtmlTextExtractor(HTMLParser):
    _SKIP_TAGS = frozenset({"script", "style", "noscript"})
    _BLOCK_TAGS = frozenset({"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and low in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and low in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        out_lines: list[str] = []
        blank = False
        for line in lines:
            if not line:
                if out_lines and not blank:
                    out_lines.append("")
                blank = True
            else:
                out_lines.append(line)
                blank = False
        return "\n".join(out_lines).strip()


def _extract_html_text(body: str) -> str:
    parser = _HtmlTextExtractor()
    parser.feed(body)
    parser.close()
    return parser.get_text()


def http_fetch(url: str, max_chars: int = 12000) -> dict:
    """Fetch a public URL. Private, loopback and link-local destinations are refused."""
    from .security import guarded_get

    try:
        eff_chars = max(1, min(int(max_chars or 12000), _HTTP_FETCH_MAX_CHARS))
    except (TypeError, ValueError):
        eff_chars = 12000
    eff_bytes = min(max(eff_chars * 4, 65536), _HTTP_FETCH_MAX_BYTES)
    result = guarded_get(url, max_bytes=eff_bytes)
    if "error" in result:
        return {"ok": False, "error": result["error"]}
    body = result["text"]
    if "html" in (result.get("content_type") or "").lower():
        body = _extract_html_text(body)
    return {"ok": bool(result.get("ok")), "status": result.get("status"),
            "url": result.get("final_url"), "content": body[:eff_chars]}


def web_search(query: str, max_results: int = 8) -> dict:
    from . import security

    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    result = security.guarded_get(
        url,
        max_bytes=256_000,
        timeout=30.0,
        user_agent="Mozilla/5.0 (X11; Linux x86_64)",
    )
    if not result.get("ok"):
        return {"ok": False, "error": str(result.get("error") or f"HTTP {result.get('status')}")}
    text = str(result.get("text") or "")
    hits = []
    for m in re.finditer(r'<a rel="nofollow" class="result__a" href="([^"]+)">(.*?)</a>', text, re.S):
        link, title = m.group(1), re.sub(r"<[^>]+>", "", m.group(2))
        link = urllib.parse.unquote(link.split("uddg=")[-1].split("&")[0]) if "uddg=" in link else link
        hits.append({"title": html.unescape(title).strip(), "url": link})
        if len(hits) >= max_results:
            break
    return {"ok": bool(hits), "query": query, "results": hits}


def _http_client(httpx_mod: Any, timeout: float, base: str) -> Any:
    try:
        from . import providers as _prov_mod
        trust = not _prov_mod._is_local_url(base)
    except ImportError:
        trust = False
    try:
        return httpx_mod.Client(timeout=timeout, trust_env=trust)
    except TypeError:
        return httpx_mod.Client(timeout=timeout)


def model_list() -> dict:
    import httpx

    out = {}
    sources = []
    try:  # catalog: every known profile, including the stopped ones
        from models import registry

        for card in registry.status()["models"]:
            sources.append((card["id"], card["base"], card["online"], card["gpus"]))
    except (ImportError, RuntimeError):
        sources = [
            ("local", MODEL_BASE, None, []),
            ("ollama", "http://127.0.0.1:11434", None, []),
        ]
    for name, base, known, gpus in sources:
        if not base:
            out[name] = None
            continue
        if known is not None:
            out[name] = {"base": base, "gpus": gpus, "online": known}
            continue
        try:
            with _http_client(httpx, 6, base) as cli:
                r = cli.get(f"{base}/v1/models")
                out[name] = [m.get("id") for m in r.json().get("data", [])]
        except (httpx.HTTPError, ValueError):
            out[name] = None
    return {"ok": True, "backends": out}


def _safe_int(val: str) -> int:
    clean = (val or "").strip()
    return int(clean) if clean.lstrip("-").isdigit() else 0


def gpu_status() -> dict:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total,utilization.gpu,"
                            "temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=6,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc)}
    rows = []
    for line in out.splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) == 6:
            rows.append({"index": _safe_int(p[0]), "name": p[1], "used_mib": _safe_int(p[2]),
                         "total_mib": _safe_int(p[3]), "util": _safe_int(p[4]), "temp": _safe_int(p[5])})
    return {"ok": True, "gpus": rows}


SCHEMA: list[dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "shell",
        "description": "Run a bash command on the host. Full device access: files, packages, systemd, network.",
        "parameters": {"type": "object", "properties": {
            "cmd": {"type": "string", "description": "bash command"},
            "cwd": {"type": "string", "description": "working directory, workspace by default"},
            "timeout": {"type": "integer", "description": "seconds, 180 by default"}},
            "required": ["cmd"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a file with line numbers.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "offset": {"type": "integer"},
            "limit": {"type": "integer"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Create or overwrite a whole file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "edit_file",
        "description": "Replace one exact fragment inside a file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "old": {"type": "string"},
            "new": {"type": "string"}, "replace_all": {"type": "boolean"}},
            "required": ["path", "old", "new"]}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List a directory with sizes.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "depth": {"type": "integer"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "grep",
        "description": "Search project files with a regular expression.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"}, "path": {"type": "string"},
            "glob": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "http_fetch",
        "description": "Fetch a page or API and return plain text.",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}, "max_chars": {"type": "integer"}},
            "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Web search (DuckDuckGo html), titles and links.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "max_results": {"type": "integer"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "model_list",
        "description": "Models on the local backends and whether they are online.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "gpu_status",
        "description": "GPU load, memory and temperature.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "skill_list",
        "description": "Search or list skills loaded from workspace/skills (supports optional query and plugin pack filter).",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Optional keyword to filter skills by name or topic"},
            "plugin": {"type": "string", "description": "Optional plugin pack id filter"},
        }}}},
    {"type": "function", "function": {
        "name": "skill_read",
        "description": "Read the full body of a skill by name.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}},
                       "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "ask_model",
        "description": ("Ask another model profile directly: 'review' (uses the configured review model), "
                        "an external API model (`api:<provider>/<model>`), or a local catalog profile. "
                        "Use it when a second opinion is worth the tokens; it does not see this conversation."),
        "parameters": {"type": "object", "properties": {
            "model": {"type": "string",
                      "description": "review, api:<provider>/<model>, or a catalog profile id (e.g. qwen4-review)"},
            "prompt": {"type": "string",
                       "description": "the full question, self-contained"},
            "max_tokens": {"type": "integer"}},
            "required": ["model", "prompt"]}}},
    {"type": "function", "function": {
        "name": "ctx_search",
        "description": "BM25 search across local SQLite FTS5 indexed tool outputs, logs, and files.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"},
            "source_id": {"type": "string"},
            "limit": {"type": "integer"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "ctx_index",
        "description": "Index a workspace file or text into local SQLite FTS5 instead of dumping raw text in chat.",
        "parameters": {"type": "object", "properties": {
            "path_or_text": {"type": "string"},
            "label": {"type": "string"}},
            "required": ["path_or_text"]}}},
    {"type": "function", "function": {
        "name": "ctx_stats",
        "description": "Report bytes and context savings from local SQLite FTS5 indexing.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "doc_ingest",
        "description": "Parse a PDF, Office file (.docx/.pptx/.xlsx), or scanned image with page markers & optional OCR, and index it into Context Vault.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "file path inside workspace"},
            "label": {"type": "string", "description": "optional citation label"},
            "ocr": {"type": "string", "enum": ["auto", "force", "off"]},
            "page_start": {"type": "integer"},
            "page_end": {"type": "integer"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "device_exec",
        "description": "Run a sandboxed action on a paired remote Device Agent over outbound long-poll.",
        "parameters": {"type": "object", "properties": {
            "device_id": {"type": "string", "description": "paired device id (e.g. dev_...)"},
            "action": {"type": "string", "enum": ["list_dir", "read_file", "write_file", "run_shell"]},
            "path": {"type": "string", "description": "relative path inside device root"},
            "content": {"type": "string", "description": "file content for write_file"},
            "command": {"type": "string", "description": "command for run_shell"},
            "timeout": {"type": "number", "description": "command timeout in seconds"}},
            "required": ["device_id", "action"]}}},
    {"type": "function", "function": {
        "name": "memory_graph_add",
        "description": "Store a durable temporal fact in the user's knowledge graph with optional citation.",
        "parameters": {"type": "object", "properties": {
            "subject": {"type": "string"},
            "predicate": {"type": "string"},
            "object_value": {"type": "string"},
            "citation": {"type": "string"},
            "subject_kind": {"type": "string"},
            "confidence": {"type": "number"},
            "supersede": {"type": "boolean"}},
            "required": ["subject", "predicate", "object_value"]}}},
    {"type": "function", "function": {
        "name": "memory_graph_query",
        "description": "Query active or historical facts from the user's temporal knowledge graph.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"},
            "subject": {"type": "string"},
            "predicate": {"type": "string"},
            "as_of": {"type": "number", "description": "optional UNIX timestamp for point-in-time query"},
            "include_history": {"type": "boolean"},
            "limit": {"type": "integer"}}}}},
]

def ctx_search(query: str, source_id: str = "", limit: int = 5) -> dict:
    from . import ctx_index as _ctx_idx

    scope = _ctx_idx.current_ctx_scope()
    return _ctx_idx.search(
        query,
        session_id=scope.get("session_id", ""),
        owner=scope["owner"] if "owner" in scope else None,
        allow_legacy=bool(scope.get("allow_legacy")),
        source_id=source_id,
        limit=limit,
    )


def ctx_index_tool(path_or_text: str, label: str = "") -> dict:
    from . import ctx_index as _ctx_idx
    from . import doc_ingest as _doc_ingest

    scope = _ctx_idx.current_ctx_scope()
    raw = path_or_text or ""
    eff_label = label.strip()
    if "\n" not in raw and len(raw) < 400:
        rc = _remote_ctx()
        if rc:
            host, rroot = rc
            try:
                rpath = _resolve_remote_path(rroot, raw)
            except PermissionError as exc:
                return {"ok": False, "error": str(exc)}
            except Exception:
                rpath = ""
            if rpath:
                py = (
                    "import json, pathlib, sys\n"
                    "p = pathlib.Path(sys.argv[1])\n"
                    "max_b = int(sys.argv[2])\n"
                    "if not p.is_file():\n"
                    "  print(json.dumps({'kind': 'missing'})); sys.exit(0)\n"
                    "try:\n"
                    "  with p.open('rb') as fh:\n"
                    "    data = fh.read(max_b + 1)\n"
                    "  if len(data) > max_b:\n"
                    "    print(json.dumps({'kind': 'error', 'error': f'file exceeded {max_b} byte read limit'})); sys.exit(0)\n"
                    "  print(json.dumps({'kind': 'ok', 'content': data.decode('utf-8', errors='replace')}, ensure_ascii=False))\n"
                    "except OSError as exc:\n"
                    "  print(json.dumps({'kind': 'error', 'error': str(exc)}))\n"
                )
                proc = _ssh_exec(host, f"python3 -c {shlex.quote(py)} {shlex.quote(rpath)} {_MAX_READ_FILE_BYTES}")
                if proc.returncode != 0:
                    return {"ok": False, "error": (proc.stderr or proc.stdout or f"remote ssh error ({proc.returncode})").strip()[:300]}
                try:
                    rf = json.loads((proc.stdout or "").strip())
                except ValueError:
                    return {"ok": False, "error": "invalid remote ctx_index response"}
                if not isinstance(rf, dict):
                    return {"ok": False, "error": "invalid remote ctx_index response"}
                if rf.get("kind") == "ok" and isinstance(rf.get("content"), str):
                    raw = rf["content"]
                    eff_label = eff_label or Path(path_or_text).name
                elif rf.get("kind") == "error":
                    return {"ok": False, "error": str(rf.get("error") or "remote read failed")}
                elif rf.get("kind") != "missing":
                    return {"ok": False, "error": "unexpected remote ctx_index status"}
        else:
            try:
                p = _resolve(raw)
            except PermissionError as exc:
                return {"ok": False, "error": str(exc)}
            except Exception:
                p = None
            if p is not None and p.is_file() and _doc_ingest.is_rich_document(p):
                return _doc_ingest.ingest_and_index(
                    p,
                    label=eff_label or p.name,
                    session_id=scope.get("session_id", ""),
                    owner=scope.get("owner", ""),
                )
            if p is not None and p.is_file():
                try:
                    with p.open("rb") as fh:
                        raw_bytes = fh.read(_MAX_READ_FILE_BYTES + 1)
                except OSError as exc:
                    return {"ok": False, "error": str(exc)}
                if len(raw_bytes) > _MAX_READ_FILE_BYTES:
                    return {"ok": False, "error": f"file exceeded {_MAX_READ_FILE_BYTES} byte read limit"}
                raw = raw_bytes.decode("utf-8", errors="replace")
                eff_label = eff_label or p.name
    return _ctx_idx.index_text(
        raw,
        label=eff_label or "indexed_text",
        session_id=scope.get("session_id", ""),
        owner=scope.get("owner", ""),
        context_bytes=160,
    )


def doc_ingest_tool(
    path: str,
    label: str = "",
    ocr: str = "auto",
    page_start: int = 1,
    page_end: int = 0,
) -> dict:
    from . import ctx_index as _ctx_idx
    from . import doc_ingest as _doc_ingest

    scope = _ctx_idx.current_ctx_scope()
    try:
        target = _resolve(path)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return _doc_ingest.ingest_and_index(
        target,
        label=label,
        ocr=ocr,
        page_start=page_start,
        page_end=page_end,
        session_id=scope.get("session_id", ""),
        owner=scope.get("owner", ""),
    )


def ctx_stats_tool() -> dict:
    from . import ctx_index as _ctx_idx

    scope = _ctx_idx.current_ctx_scope()
    return _ctx_idx.stats(
        session_id=scope.get("session_id", ""),
        owner=scope["owner"] if "owner" in scope else None,
        allow_legacy=bool(scope.get("allow_legacy")),
    )


def device_exec(
    device_id: str,
    action: str,
    path: str = ".",
    content: str = "",
    command: str = "",
    timeout: float = 30.0,
) -> dict:
    from . import ctx_index as _ctx_idx
    from . import devices as _devices_mod

    scope = _ctx_idx.current_ctx_scope()
    try:
        eff_timeout = max(1.0, min(300.0, float(30.0 if timeout is None else timeout)))
    except (TypeError, ValueError):
        eff_timeout = 30.0
    params: dict[str, Any] = {"path": path}
    if action == "write_file":
        params["content"] = content
    elif action == "run_shell":
        params["command"] = command
        params["timeout"] = eff_timeout
    res = _devices_mod.dispatch_sync(
        device_id,
        action,
        params,
        owner=scope["owner"] if "owner" in scope else None,
        allow_legacy=bool(scope.get("allow_legacy")),
        timeout=max(5.0, eff_timeout),
    )
    if res.get("ok") and isinstance(res.get("result"), dict):
        r = dict(res["result"])
        if isinstance(r.get("content"), str):
            r["content"] = _clip(r["content"])
        if isinstance(r.get("stdout"), str):
            r["stdout"] = _clip(r["stdout"])
        res["result"] = r
    return res


def memory_graph_add(
    subject: str,
    predicate: str,
    object_value: str,
    citation: str = "",
    subject_kind: str = "concept",
    confidence: float = 1.0,
    supersede: bool = True,
) -> dict:
    from . import ctx_index as _ctx_idx
    from . import memory_graph as _mg

    scope = _ctx_idx.current_ctx_scope()
    try:
        return _mg.assert_fact(
            scope.get("owner", ""),
            subject,
            predicate,
            object_value,
            citation=citation,
            subject_kind=subject_kind,
            confidence=confidence,
            supersede=supersede,
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}


def memory_graph_query(
    query: str = "",
    subject: str = "",
    predicate: str = "",
    as_of: float | None = None,
    include_history: bool = False,
    limit: int = 20,
) -> dict:
    from . import ctx_index as _ctx_idx
    from . import memory_graph as _mg

    scope = _ctx_idx.current_ctx_scope()
    return _mg.query_graph(
        scope["owner"] if "owner" in scope else None,
        query=query,
        subject=subject,
        predicate=predicate,
        as_of=as_of,
        include_history=include_history,
        allow_legacy=bool(scope.get("allow_legacy")),
        limit=limit,
    )


REGISTRY: dict[str, Callable[..., dict]] = {
    "shell": shell,
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "list_dir": list_dir,
    "grep": grep,
    "http_fetch": http_fetch,
    "web_search": web_search,
    "model_list": model_list,
    "gpu_status": gpu_status,
    "ctx_search": ctx_search,
    "ctx_index": ctx_index_tool,
    "ctx_stats": ctx_stats_tool,
    "doc_ingest": doc_ingest_tool,
    "device_exec": device_exec,
    "memory_graph_add": memory_graph_add,
    "memory_graph_query": memory_graph_query,
}


def register_models(models_module) -> None:
    """One model name in the UI; other engines reachable as tools.

    The chat client picks `miyori-agent` and nothing else. Review passes and vision
    belong to the agent, not to the menu (ADR-0006), so they are tools: the model asks
    for a second opinion by naming the profile it wants.
    """

    def ask_model(model: str, prompt: str, max_tokens: int = 1024) -> dict:
        import httpx
        from . import providers as providers_mod

        target = (model or "").strip()
        if not target:
            return {"ok": False, "error": "model name is required"}

        if target.lower() in ("review", "qwen4-review"):
            configured_review = providers_mod.get_review_model()
            if configured_review:
                target = configured_review
            else:
                profiles_fn = getattr(models_module, "profiles", None)
                prof = (profiles_fn() or {}).get(target) if callable(profiles_fn) else None
                if callable(profiles_fn):
                    ext_missing = (
                        not prof
                        or (
                            prof.get("backend") == "external"
                            and (not prof.get("base") or (prof.get("token_env") and not models_module.token_for(target)))
                        )
                    )
                    if ext_missing:
                        return {
                            "ok": False,
                            "error": (
                                f"review model '{target}' is not configured "
                                "(select a review model in Settings / API & Orchestrator or set provider credentials)"
                            ),
                        }

        if target.startswith("api:"):
            res = providers_mod.ask_external_sync(target, prompt, max_tokens=max_tokens)
            if res.get("ok"):
                res["content"] = _clip(str(res.get("content") or ""))
            return res

        try:
            base = models_module.base_for(target)
        except Exception as exc:  # noqa: BLE001 - an unknown id is a normal mistake
            if target.lower() in ("review", "qwen4-review"):
                return {
                    "ok": False,
                    "error": (
                        f"review model '{target}' is not configured "
                        "(select a review model in Settings / API & Orchestrator or set provider credentials)"
                    ),
                }
            return {"ok": False, "error": f"unknown model: {target} ({exc})"}

        prompt_est = max(1, len(prompt or "") // 3) + 32
        safe_max = max(64, int(max_tokens))
        assert_fits_fn = getattr(models_module, "assert_fits", None)
        if callable(assert_fits_fn):
            try:
                safe_max = int(assert_fits_fn(target, prompt_est, safe_max))
            except Exception as exc:  # noqa: BLE001 - strict 524K context ceiling
                return {"ok": False, "error": str(exc)}

        # A capability the agent owns is started by the agent, not by the operator:
        # a vision or review profile marked autostart comes up on first use.
        try:
            if not models_module.online(target):
                prof = models_module.profiles().get(target) or {}
                if prof.get("autostart"):
                    models_module.launch(target)
        except Exception:  # noqa: BLE001 - launch trouble shows up as the HTTP error below
            pass
        body = {"model": target, "messages": [{"role": "user", "content": prompt}],
                "max_tokens": int(safe_max), "stream": False,
                "chat_template_kwargs": {"enable_thinking": False}}
        headers = {"content-type": "application/json"}
        token = models_module.token_for(target)
        if token:
            headers["authorization"] = f"Bearer {token}"
        try:
            with _http_client(httpx, 600, base) as client:
                resp = client.post(f"{base.rstrip('/')}/v1/chat/completions",
                                   json=body, headers=headers)
            if resp.status_code >= 400:
                return {"ok": False, "error": f"model HTTP {resp.status_code}: {resp.text[:300]}"}
            data = resp.json()
        except Exception as exc:  # noqa: BLE001 - a dead engine is a tool result, not a crash
            return {"ok": False, "error": f"{target} did not answer: {type(exc).__name__}: {exc}"}
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        return {"ok": True, "model": target, "content": _clip(text.strip()),
                "usage": data.get("usage") or {}}

    REGISTRY["ask_model"] = ask_model


def register_skills(skills_module) -> None:
    def _list(query: str = "", plugin: str = "") -> dict:
        fn = skills_module.index
        try:
            params = inspect.signature(fn).parameters
            accepts_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()) or (
                "query" in params and "plugin" in params
            )
        except (TypeError, ValueError):
            accepts_kw = False
        items = fn(query=query, plugin=plugin) if accepts_kw else fn()
        return {"ok": True, "skills": items}

    def _read(name: str) -> dict:
        body = skills_module.read(name)
        return {"ok": bool(body), "name": name, "content": _clip(body)} if body else \
            {"ok": False, "error": f"skill not found: {name}"}

    REGISTRY["skill_list"] = _list
    REGISTRY["skill_read"] = _read


def register_mcp(mcp_tools: dict[str, Callable[..., dict]]) -> None:
    REGISTRY.update(mcp_tools)


def schemas() -> list[dict[str, Any]]:
    return list(SCHEMA)


def call(name: str, args: dict[str, Any]) -> dict:
    fn = REGISTRY.get(name)
    if fn is None:
        return {"ok": False, "error": f"unknown tool: {name}"}
    try:
        return fn(**args)
    except TypeError as exc:
        return {"ok": False, "error": f"bad arguments for {name}: {exc}"}
    except Exception as exc:  # tool code must never kill the loop
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------- workspace file inspection & archive

_MAX_PREVIEW_BYTES = 10 * 1024 * 1024
_MAX_ZIP_BYTES = 50 * 1024 * 1024


def safe_workspace_file(root: Path, relpath: str) -> Path:
    clean = (relpath or "").replace("\\", "/").lstrip("/")
    if not clean or clean in (".", ".."):
        raise ValueError("empty path")
    resolved_root = root.resolve()
    target = (resolved_root / clean).resolve()
    if not target.is_relative_to(resolved_root) or target == resolved_root:
        raise ValueError("path outside workspace")
    if resolved_root == WORKSPACE.resolve() and target.relative_to(resolved_root).parts[0] in ("mcp", "users"):
        raise ValueError("protected workspace directory")
    return target


def list_workspace_files(root: Path | str, kind: str = "local", ssh_host: str = "") -> dict[str, Any]:
    if kind == "remote" and ssh_host:
        py = (
            "import json, os, pathlib, sys\n"
            "base = pathlib.Path(sys.argv[1]); base_r = base.resolve()\n"
            "skip = {'.git','node_modules','__pycache__','.venv','venv','.cache'}; items = []\n"
            "if base.is_dir():\n"
            "  for cur, dirs, files in os.walk(base):\n"
            "    dirs[:] = sorted(d for d in dirs if d not in skip)\n"
            "    rel_dir = pathlib.Path(cur).relative_to(base)\n"
            "    for fn in sorted(files):\n"
            "      fp = pathlib.Path(cur)/fn\n"
            "      rel = (rel_dir / fn).as_posix() if str(rel_dir) != '.' else fn\n"
            "      try:\n"
            "        rfp = fp.resolve()\n"
            "        if not rfp.is_relative_to(base_r): continue\n"
            "        st = rfp.stat(); items.append({'path': rel, 'size': st.st_size, 'mtime': st.st_mtime})\n"
            "      except OSError: pass\n"
            "      if len(items) >= 400: break\n"
            "    if len(items) >= 400: break\n"
            "items.sort(key=lambda x: x['path'].lower())\n"
            "htmls = [x['path'] for x in items if x['path'].lower().endswith(('.html', '.htm'))]\n"
            "entry = 'index.html' if 'index.html' in htmls else (htmls[0] if htmls else '')\n"
            "print(json.dumps({'ok': True, 'root': str(base), 'files': items, 'entry_html': entry}))"
        )
        proc = _ssh_exec(ssh_host, f"python3 -c {shlex.quote(py)} {shlex.quote(str(root))}", timeout=15)
        try:
            return json.loads(proc.stdout.strip())
        except ValueError:
            return {"ok": False, "root": str(root), "files": [], "entry_html": "",
                    "error": (proc.stderr or proc.stdout or "remote list failed").strip()[:300]}

    base = Path(root).expanduser().resolve()
    ws_root = WORKSPACE.resolve()
    files_out: list[dict[str, Any]] = []
    if base.is_dir():
        for cur, dirs, files in os.walk(base):
            cur_p = Path(cur).resolve()
            dirs[:] = sorted(
                d for d in dirs
                if d not in SKIP_DIRS and not (cur_p == ws_root and d in ("mcp", "users"))
            )
            rel_dir = Path(cur).relative_to(base)
            for fn in sorted(files):
                fp = Path(cur) / fn
                try:
                    resolved_fp = fp.resolve()
                    if not resolved_fp.is_relative_to(base):
                        continue
                    st = resolved_fp.stat()
                    rel = (rel_dir / fn).as_posix() if str(rel_dir) != "." else fn
                    files_out.append({"path": rel, "size": st.st_size, "mtime": st.st_mtime})
                except OSError:
                    continue
                if len(files_out) >= 400:
                    break
            if len(files_out) >= 400:
                break
    files_out.sort(key=lambda x: x["path"].lower())
    htmls = [x["path"] for x in files_out if x["path"].lower().endswith((".html", ".htm"))]
    entry = "index.html" if "index.html" in htmls else (htmls[0] if htmls else "")
    return {"ok": True, "root": str(base), "files": files_out, "entry_html": entry}


def read_workspace_bytes(root: Path | str, relpath: str, kind: str = "local", ssh_host: str = "") -> bytes:
    clean = (relpath or "").replace("\\", "/").lstrip("/")
    if not clean or ".." in Path(clean).parts:
        raise ValueError("invalid relative path")
    if kind == "remote" and ssh_host:
        py = (
            "import base64, pathlib, sys; base = pathlib.Path(sys.argv[1]).resolve(); "
            "p = (base / sys.argv[2]).resolve(); "
            "assert p.is_relative_to(base) and p.is_file() and p.stat().st_size <= 10485760; "
            "sys.stdout.write(base64.b64encode(p.read_bytes()).decode('ascii'))"
        )
        proc = _ssh_exec(ssh_host, f"python3 -c {shlex.quote(py)} {shlex.quote(str(root))} {shlex.quote(clean)}", timeout=20)
        if proc.returncode != 0:
            raise FileNotFoundError(clean)
        import base64
        return base64.b64decode(proc.stdout.strip())

    target = safe_workspace_file(Path(root), clean)
    if not target.is_file():
        raise FileNotFoundError(clean)
    if target.stat().st_size > _MAX_PREVIEW_BYTES:
        raise ValueError("file too large")
    return target.read_bytes()


def write_workspace_text(root: Path | str, relpath: str, content: str, kind: str = "local", ssh_host: str = "") -> dict[str, Any]:
    clean = (relpath or "").replace("\\", "/").lstrip("/")
    if not clean or ".." in Path(clean).parts:
        raise ValueError("invalid relative path")
    if kind == "remote" and ssh_host:
        py = (
            "import pathlib, sys; base = pathlib.Path(sys.argv[1]).resolve(); "
            "p = (base / sys.argv[2]).resolve(); assert p.is_relative_to(base) and p != base; "
            "data = sys.stdin.read(); p.parent.mkdir(parents=True, exist_ok=True); "
            "p.write_text(data, encoding='utf-8'); print(len(data.encode()))"
        )
        proc = _ssh_exec(ssh_host, f"python3 -c {shlex.quote(py)} {shlex.quote(str(root))} {shlex.quote(clean)}", input_text=content, timeout=20)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "remote write failed").strip()[:300])
        return {"ok": True, "path": clean, "bytes": int(proc.stdout.strip() or "0")}

    target = safe_workspace_file(Path(root), clean)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"ok": True, "path": clean, "bytes": len(content.encode("utf-8"))}


def zip_workspace_bytes(root: Path | str, kind: str = "local", ssh_host: str = "") -> bytes:
    if kind == "remote" and ssh_host:
        import base64
        py = (
            "import base64, io, os, pathlib, sys, zipfile; base = pathlib.Path(sys.argv[1]).resolve(); "
            "buf = io.BytesIO(); skip = {'.git','node_modules','__pycache__','.venv','venv','.cache'}; tot = 0; "
            "with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:\n"
            "  for cur, dirs, files in os.walk(base):\n"
            "    dirs[:] = sorted(d for d in dirs if d not in skip)\n"
            "    rel_dir = pathlib.Path(cur).relative_to(base)\n"
            "    for fn in sorted(files):\n"
            "      fp = pathlib.Path(cur)/fn\n"
            "      try:\n"
            "        rfp = fp.resolve()\n"
            "        if not rfp.is_relative_to(base): continue\n"
            "        sz = rfp.stat().st_size\n"
            "      except OSError: continue\n"
            "      if tot + sz > 52428800: continue\n"
            "      tot += sz\n"
            "      arc = (rel_dir/fn).as_posix() if str(rel_dir) != '.' else fn\n"
            "      zf.write(rfp, arcname=arc)\n"
            "sys.stdout.write(base64.b64encode(buf.getvalue()).decode('ascii'))"
        )
        proc = _ssh_exec(ssh_host, f"python3 -c {shlex.quote(py)} {shlex.quote(str(root))}", timeout=45)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "remote zip failed").strip()[:300])
        return base64.b64decode(proc.stdout.strip())

    import io
    import zipfile

    base = Path(root).expanduser().resolve()
    ws_root = WORKSPACE.resolve()
    if not base.is_dir():
        raise FileNotFoundError(str(base))
    buf = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for cur, dirs, files in os.walk(base):
            cur_p = Path(cur).resolve()
            dirs[:] = sorted(
                d for d in dirs
                if d not in SKIP_DIRS and not (cur_p == ws_root and d in ("mcp", "users"))
            )
            rel_dir = Path(cur).relative_to(base)
            for fn in sorted(files):
                fp = Path(cur) / fn
                try:
                    resolved_fp = fp.resolve()
                    if not resolved_fp.is_relative_to(base):
                        continue
                    sz = resolved_fp.stat().st_size
                except OSError:
                    continue
                if total + sz > _MAX_ZIP_BYTES:
                    continue
                total += sz
                arc = (rel_dir / fn).as_posix() if str(rel_dir) != "." else fn
                zf.write(resolved_fp, arcname=arc)
    return buf.getvalue()
