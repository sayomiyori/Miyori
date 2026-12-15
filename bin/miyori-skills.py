#!/usr/bin/env python3
"""CLI for Miyori skills git/subtree versioning (`list`, `history`, `rollback`, `subtree-add`, `subtree-pull`)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import skills  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage Miyori workspace skills and git/subtree history")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List indexed skills")

    p_hist = sub.add_parser("history", help="Show git commit history for skills")
    p_hist.add_argument("name", nargs="?", default="", help="Optional skill slug")
    p_hist.add_argument("--limit", type=int, default=20)

    p_rb = sub.add_parser("rollback", help="Rollback a skill SKILL.md to a commit SHA")
    p_rb.add_argument("name", help="Skill slug")
    p_rb.add_argument("rev", help="7-40 hex git commit SHA")

    p_add = sub.add_parser("subtree-add", help="Import an external skill repo via git subtree")
    p_add.add_argument("prefix", help="Subdirectory slug inside workspace/skills")
    p_add.add_argument("repo_url", help="Git repository URL or local path")
    p_add.add_argument("--ref", default="main")

    p_pull = sub.add_parser("subtree-pull", help="Update a subtree skill pack")
    p_pull.add_argument("prefix", help="Subdirectory slug inside workspace/skills")
    p_pull.add_argument("repo_url", help="Git repository URL or local path")
    p_pull.add_argument("--ref", default="main")

    args = parser.parse_args(argv)
    if args.cmd == "list":
        skills.load()
        print(json.dumps({"ok": True, "skills": skills.list_detailed()}, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "history":
        print(json.dumps({"ok": True, "history": skills.skill_history(args.name, limit=args.limit)}, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "rollback":
        res = skills.rollback_skill(args.name, args.rev)
        print(json.dumps({"ok": True, "skill": res}, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "subtree-add":
        res = skills.import_subtree(args.prefix, args.repo_url, ref=args.ref, update=False)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "subtree-pull":
        res = skills.import_subtree(args.prefix, args.repo_url, ref=args.ref, update=True)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
