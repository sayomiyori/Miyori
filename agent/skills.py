"""Skills index: every SKILL.md under workspace/skills becomes a callable card."""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

WORKSPACE = Path(os.environ.get("MIYORI_WORKSPACE", Path.home() / "miyori" / "workspace"))
SKILLS_DIR = Path(os.environ.get("MIYORI_SKILLS_DIR", WORKSPACE / "skills"))
MAX_BODY = 24000
PROMPT_LIMIT = int(os.environ.get("MIYORI_SKILL_PROMPT_LIMIT", "30"))
PROMPT_DESC_MAX = int(os.environ.get("MIYORI_SKILL_DESC_MAX", "100"))
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")

_cache: dict[str, dict[str, str]] = {}
_loaded = False


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    head = text[3:end]
    body = text[end + 4:]
    meta: dict[str, str] = {}
    for line in head.splitlines():
        if ":" in line and not line.strip().startswith("#"):
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip().strip("'\"")
    return meta, body.lstrip("\n")


def load() -> None:
    global _loaded
    _cache.clear()
    _loaded = True
    if not SKILLS_DIR.is_dir():
        return
    for path in SKILLS_DIR.rglob("SKILL.md"):
        rel = path.relative_to(SKILLS_DIR)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        meta, body = _front_matter(text)
        name = meta.get("name") or rel.parent.name or rel.stem
        desc = meta.get("description") or ""
        if not desc:
            m = re.search(r"^#\s+(.+)$", body, re.M)
            desc = m.group(1).strip() if m else ""
        _cache[name] = {"name": name, "description": desc[:400],
                        "path": str(path), "body": body[:MAX_BODY]}


def ensure() -> None:
    if not _loaded:
        load()


def index() -> list[dict[str, str]]:
    ensure()
    return sorted(({"name": v["name"], "description": v["description"]}
                   for v in _cache.values()), key=lambda x: x["name"])


def list_detailed() -> list[dict[str, object]]:
    load()
    root_resolved = SKILLS_DIR.resolve()
    items: list[dict[str, object]] = []
    for v in _cache.values():
        p = Path(v["path"]).resolve()
        editable = root_resolved in p.parents
        slug = p.parent.name if p.name == "SKILL.md" else p.stem
        items.append({
            "name": v["name"],
            "slug": slug,
            "description": v["description"],
            "body": v["body"],
            "editable": editable,
        })
    items.sort(key=lambda x: str(x["name"]).lower())
    return items


def save_skill(name: str, description: str, body: str) -> dict[str, object]:
    slug = re.sub(r"[^a-z0-9_-]+", "-", (name or "").strip().lower()).strip("-")
    if not _SLUG_RE.fullmatch(slug):
        raise ValueError("skill name must match ^[a-z0-9][a-z0-9_-]{1,48}$")
    clean_body = (body or "").strip()[:MAX_BODY]
    if not clean_body:
        raise ValueError("skill body cannot be empty")
    clean_desc = " ".join((description or "").split())[:400] or slug
    root_resolved = SKILLS_DIR.resolve()
    skill_dir = (root_resolved / slug).resolve()
    if skill_dir.parent != root_resolved:
        raise ValueError("invalid skill path")
    skill_dir.mkdir(parents=True, exist_ok=True)
    md = (
        f"---\n"
        f"name: {slug}\n"
        f"description: {json.dumps(clean_desc, ensure_ascii=False)}\n"
        f"---\n\n"
        f"{clean_body}\n"
    )
    (skill_dir / "SKILL.md").write_text(md, encoding="utf-8")
    load()
    return {
        "name": slug,
        "slug": slug,
        "description": clean_desc,
        "body": clean_body,
        "editable": True,
    }


def delete_skill(name: str) -> bool:
    load()
    target_key = (name or "").strip()
    if not target_key:
        return False
    item = _cache.get(target_key)
    if not item:
        low = target_key.lower()
        for key, val in _cache.items():
            if key.lower() == low or Path(val["path"]).parent.name.lower() == low:
                item = val
                break
    if not item:
        return False
    root_resolved = SKILLS_DIR.resolve()
    p = Path(item["path"]).resolve()
    if p.parent == root_resolved:
        p.unlink(missing_ok=True)
    elif root_resolved in p.parents and p.parent.parent == root_resolved:
        shutil.rmtree(p.parent, ignore_errors=False)
    else:
        return False
    load()
    return True


def read(name: str) -> str:
    ensure()
    item = _cache.get(name)
    if not item:
        low = name.lower()
        for key, val in _cache.items():
            if key.lower() == low:
                item = val
                break
    return item["body"] if item else ""


def _prompt_limit() -> int:
    raw = os.environ.get("MIYORI_SKILL_PROMPT_LIMIT")
    return int(raw) if raw is not None else PROMPT_LIMIT


def _prompt_desc_max() -> int:
    raw = os.environ.get("MIYORI_SKILL_DESC_MAX")
    return int(raw) if raw is not None else PROMPT_DESC_MAX


def prompt_block(limit: int | None = None) -> str:
    all_items = index()
    if not all_items:
        return ""
    cap = max(1, _prompt_limit() if limit is None else int(limit))
    desc_max = max(20, _prompt_desc_max())
    items = all_items[:cap]
    lines = ["Available skills (read the body with skill_read when needed):"]
    for it in items:
        desc = " ".join((it["description"] or "").split())
        if len(desc) > desc_max:
            desc = desc[: desc_max - 1].rstrip() + "…"
        lines.append(f"- {it['name']}: {desc}" if desc else f"- {it['name']}")
    if len(all_items) > len(items):
        lines.append(f"... (+{len(all_items) - len(items)} more skills; call skill_list to browse)")
    return "\n".join(lines)


def write_json(path: Path) -> None:
    ensure()
    path.write_text(json.dumps(index(), ensure_ascii=False, indent=2), encoding="utf-8")
