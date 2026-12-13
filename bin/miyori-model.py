#!/usr/bin/env python3
"""miyori-model - model switchboard from the server shell.

    miyori-model list
    miyori-model status
    miyori-model switch agent qwen4-local
    miyori-model switch media vision-vllm
    miyori-model role chat qwen4-long
    miyori-model start qwen4-local
    miyori-model stop vision-vllm
    miyori-model restart qwen4-local
    miyori-model test qwen4-local
    miyori-model test qwen4-local tool ctx
    miyori-model check

The board and the agent daemon call the same module over HTTP (/api/models),
so there is one source of truth: the catalog file plus state.json under flock.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(os.environ.get("MIYORI_ROOT", Path.home() / "miyori"))


def _load_env(path: Path) -> None:
    """Pick up the env file so the CLI works outside systemd."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), os.path.expandvars(value.strip().strip('"').strip("'")))


def _load_default_env() -> None:
    candidates = [
        os.environ.get("MIYORI_ENV_FILE"),
        ROOT / "config" / "miyori" / "miyori.env",
        ROOT / "config" / "miyori.env",
    ]
    for item in candidates:
        if not item:
            continue
        p = Path(item)
        if p.is_file():
            _load_env(p)


if not os.environ.get("PYTEST_CURRENT_TEST"):
    _load_default_env()

from models import registry  # noqa: E402


def show(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "list":
            st = registry.status()
            for m in st["models"]:
                mark = "●" if m["online"] else ("◐" if m["running"] else "○")
                gpu = ",".join(str(g) for g in m["gpus"]) or "-"
                roles = ",".join(m["roles"]) or "-"
                ctx = m["context"]["max"] if not m["context_error"] else "!"
                print(f"{mark} {m['id']:<24} gpu {gpu:<7} port {str(m['port'] or '-'):<6} "
                      f"ctx {str(ctx):<8} roles {roles:<12} {m['label']}")
            return 0
        if cmd == "status":
            show(registry.status())
            return 0
        if cmd == "check":
            res = registry.switch_check()
            show(res)
            return 0 if res["ok"] else 1
        if cmd == "switch":
            pos = [x for x in rest if not x.startswith("-")]
            role, model = pos[0], pos[1]
            start = "--no-start" not in rest
            res = registry.switch(role, model, start)
            show(res)
            return 0 if res.get("ok", True) else 1
        if cmd == "role":
            show(registry.set_role(rest[0], rest[1]))
            return 0
        if cmd == "start":
            res = registry.launch(rest[0])
            show(res)
            return 0 if res.get("ok", True) else 1
        if cmd == "stop":
            res = registry.stop(rest[0])
            show(res)
            return 0 if res.get("ok", True) else 1
        if cmd == "restart":
            res = registry.restart(rest[0])
            show(res)
            return 0 if res.get("ok", True) else 1
        if cmd == "context":
            show(registry.context_limits(rest[0]))
            return 0
        if cmd == "autostart":
            out = []
            for mid, prof in registry.profiles().items():
                if prof.get("backend") == "external" or not prof.get("autostart"):
                    continue
                try:
                    out.append(registry.launch(mid))
                except registry.RegistryError as exc:
                    out.append({"ok": False, "model": mid, "error": str(exc)})
            show(out)
            return 0 if all(item.get("ok", True) for item in out) else 1
        if cmd == "test":
            model = rest[0] if rest else next(iter(registry.profiles()), "")
            ids = [x for x in rest[1:] if not x.startswith("-")]
            profs = registry.profiles()
            if model not in profs:
                print(f"no such profile: {model}", file=sys.stderr)
                return 1
            if not registry.online(model):
                print(f"{model} is not running - miyori-model start {model}", file=sys.stderr)
                return 1
            prof = profs[model]
            api_model = str(prof.get("alias") or prof.get("served_name") or model)
            try:
                from hub import model_tests
            except ImportError:
                sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hub"))
                import model_tests
            out = asyncio.run(model_tests.run(
                registry.base_for(model), api_model, ids or None,
                token=registry.token_for(model)))
            show(out)
            ok = out["summary"]["total"] and out["summary"]["passed"] == out["summary"]["total"]
            return 0 if ok else 1
        print(f"unknown command: {cmd}", file=sys.stderr)
        return 2
    except registry.RegistryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except IndexError:
        print("missing arguments, see miyori-model --help", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
