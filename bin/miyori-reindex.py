#!/usr/bin/env python3
"""Backfill existing SQLite Context Vault (ctx_fts) chunks into Qdrant."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import ctx_index  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Backfill SQLite ctx_fts chunks into Qdrant.")
    ap.add_argument("--batch-size", type=int, default=64, help="Embedding/upsert batch size (default 64).")
    args = ap.parse_args(argv)
    res = ctx_index.backfill_qdrant(batch_size=args.batch_size)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
