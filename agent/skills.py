"""Skills index and git/subtree versioning: every SKILL.md under workspace/skills becomes a callable card."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

WORKSPACE = Path(os.environ.get("MIYORI_WORKSPACE", Path.home() / "miyori" / "workspace"))
SKILLS_DIR = Path(os.environ.get("MIYORI_SKILLS_DIR", WORKSPACE / "skills"))
PLUGINS_DIR = Path(os.environ.get("MIYORI_PLUGINS_DIR", WORKSPACE / "plugins"))
MAX_BODY = 24000
PROMPT_LIMIT = int(os.environ.get("MIYORI_SKILL_PROMPT_LIMIT", "30"))
PROMPT_DESC_MAX = int(os.environ.get("MIYORI_SKILL_DESC_MAX", "100"))
PRIORITY_SKILLS = (
    "documents",
    "presentations",
    "spreadsheets",
    "pdf",
    "frontend-design-core",
    "frontend-ui-engineering",
    "ui-ux-pro-max",
    "ponytail",
    "code-reviewer",
    "debugger",
    "prompt-engineer",
    "api-design",
    "backend-dev",
    "fastapi",
    "seo-audit",
    "web-quality-audit",
    "awesome-design-md",
    "recreate",
    "playwright-visual-qa",
    "three-js",
    "animate",
    "security-review",
)
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
_REV_RE = re.compile(r"^[0-9a-f]{7,40}$")
_REF_RE = re.compile(r"^[A-Za-z0-9._/-]{1,80}$")

_cache: dict[str, dict[str, str]] = {}
_loaded = False
_SKILLS_LOCK = threading.RLock()


def _git_enabled() -> bool:
    return os.environ.get("MIYORI_SKILLS_GIT", "1").strip().lower() not in {"0", "false", "no", "off"}


def _run_git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str] | None:
    target_dir = (cwd or SKILLS_DIR).resolve()
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(target_dir),
            shell=False,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def ensure_git_repo() -> bool:
    """Initialize a local git repo inside SKILLS_DIR when MIYORI_SKILLS_GIT is enabled."""
    if not _git_enabled():
        return False
    root = SKILLS_DIR.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if not (root / ".git").exists():
        init_res = _run_git(["init"], cwd=root)
        if init_res is None or init_res.returncode != 0:
            return False
    _run_git(["config", "user.name", "Miyori Skills"], cwd=root)
    _run_git(["config", "user.email", "skills@miyori.local"], cwd=root)
    head_res = _run_git(["rev-parse", "--verify", "HEAD"], cwd=root)
    if head_res is None or head_res.returncode != 0:
        _run_git(["add", "-A"], cwd=root)
        _run_git(["commit", "--allow-empty", "-m", "skills: init repository"], cwd=root)
    return True


def _git_commit_skill(message: str) -> str | None:
    if not ensure_git_repo():
        return None
    root = SKILLS_DIR.resolve()
    _run_git(["add", "-A"], cwd=root)
    status = _run_git(["status", "--porcelain"], cwd=root)
    if status is None or not status.stdout.strip():
        head = _run_git(["rev-parse", "HEAD"], cwd=root)
        return head.stdout.strip() if head and head.returncode == 0 else None
    res = _run_git(["commit", "-m", message], cwd=root)
    if res is None or res.returncode != 0:
        return None
    head = _run_git(["rev-parse", "HEAD"], cwd=root)
    return head.stdout.strip() if head and head.returncode == 0 else None


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    head = text[3:end]
    body = text[end + 4:]
    meta: dict[str, str] = {}
    lines = head.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if not line[0].isspace() and ":" in line:
            k, _, raw_v = line.partition(":")
            key = k.strip()
            val = raw_v.strip()
            if val in (">", "|", ">-", "|-"):
                block_lines: list[str] = []
                i += 1
                while i < len(lines):
                    nxt = lines[i]
                    if nxt.strip() == "":
                        block_lines.append("")
                        i += 1
                        continue
                    if nxt[0].isspace():
                        block_lines.append(nxt.strip())
                        i += 1
                        continue
                    break
                joiner = " " if val.startswith(">") else "\n"
                meta[key] = joiner.join(part for part in block_lines if part).strip()
                continue
            meta[key] = val.strip("'\"")
        i += 1
    return meta, body.lstrip("\n")


def _plugins_dir() -> Path:
    env = (os.environ.get("MIYORI_PLUGINS_DIR") or "").strip()
    if env:
        return Path(env).expanduser()
    if PLUGINS_DIR != (WORKSPACE / "plugins"):
        return PLUGINS_DIR
    return SKILLS_DIR.parent / "plugins"


def disabled_plugins() -> set[str]:
    state_file = _plugins_dir() / "state.json"
    if not state_file.is_file():
        return set()
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    items = data.get("disabled") if isinstance(data, dict) else []
    if not isinstance(items, list):
        return set()
    return {str(x).strip().lower() for x in items if str(x).strip()}


def set_plugin_enabled(plugin_id: str, enabled: bool) -> dict[str, object]:
    pid = (plugin_id or "").strip().lower()
    if not pid:
        raise ValueError("plugin_id is required")
    cur = disabled_plugins()
    if enabled:
        cur.discard(pid)
    else:
        cur.add(pid)
    pdir = _plugins_dir()
    pdir.mkdir(parents=True, exist_ok=True)
    state_file = pdir / "state.json"
    state_file.write_text(json.dumps({"disabled": sorted(cur)}, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "plugin_id": pid, "enabled": enabled, "disabled": sorted(cur)}


def list_plugins() -> list[dict[str, object]]:
    ensure()
    cache = _cache
    dis = disabled_plugins()
    counts: dict[str, int] = {}
    for v in cache.values():
        p = (v.get("plugin") or "").strip().lower()
        if p:
            counts[p] = counts.get(p, 0) + 1
    cat_file = _plugins_dir() / "catalog.json"
    catalog_items: list[dict[str, object]] = []
    seen: set[str] = set()
    if cat_file.is_file():
        try:
            raw = json.loads(cat_file.read_text(encoding="utf-8"))
            entries = raw.get("plugins") if isinstance(raw, dict) else []
            if isinstance(entries, list):
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    pid = str(entry.get("id") or "").strip().lower()
                    if not pid:
                        continue
                    seen.add(pid)
                    catalog_items.append({
                        **entry,
                        "id": pid,
                        "enabled": pid not in dis,
                        "skills_count": counts.get(pid, int(entry.get("skills_count") or 0)),
                    })
        except (OSError, ValueError):
            pass
    for pid, cnt in sorted(counts.items()):
        if pid not in seen:
            catalog_items.append({
                "id": pid,
                "name": pid,
                "description": "",
                "enabled": pid not in dis,
                "skills_count": cnt,
                "mcp_servers": [],
            })
    catalog_items.sort(key=lambda x: str(x.get("id") or ""))
    return catalog_items


def load() -> None:
    global _cache, _loaded
    with _SKILLS_LOCK:
        new_cache: dict[str, dict[str, str]] = {}
        if SKILLS_DIR.is_dir():
            root_resolved = SKILLS_DIR.resolve()
            for path in SKILLS_DIR.rglob("SKILL.md"):
                try:
                    resolved = path.resolve()
                except OSError:
                    continue
                if not resolved.is_file() or not resolved.is_relative_to(root_resolved):
                    continue
                rel = path.relative_to(SKILLS_DIR)
                try:
                    text = resolved.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                meta, body = _front_matter(text)
                name = meta.get("name") or rel.parent.name or rel.stem
                desc = meta.get("description") or ""
                if not desc:
                    m = re.search(r"^#\s+(.+)$", body, re.M)
                    desc = m.group(1).strip() if m else ""
                plugin = (meta.get("plugin") or meta.get("pack") or "").strip().lower()
                new_cache[name] = {
                    "name": name,
                    "description": desc[:400],
                    "plugin": plugin,
                    "path": str(resolved),
                    "body": body[:MAX_BODY],
                }
        _cache = new_cache
        _loaded = True


def ensure() -> None:
    if not _loaded:
        load()


def index(query: str = "", plugin: str = "") -> list[dict[str, str]]:
    ensure()
    cache = _cache
    dis = disabled_plugins()
    q = (query or "").strip().lower()
    p_filter = (plugin or "").strip().lower()
    out: list[dict[str, str]] = []
    for v in cache.values():
        vp = (v.get("plugin") or "").strip().lower()
        if vp and vp in dis:
            continue
        if p_filter and vp != p_filter:
            continue
        if q:
            hay = f"{v['name']} {v['description']} {vp}".lower()
            if q not in hay:
                continue
        entry: dict[str, str] = {"name": v["name"], "description": v["description"]}
        if vp:
            entry["plugin"] = vp
        out.append(entry)
    out.sort(key=lambda x: x["name"])
    return out


def list_detailed() -> list[dict[str, object]]:
    load()
    cache = _cache
    dis = disabled_plugins()
    root_resolved = SKILLS_DIR.resolve()
    items: list[dict[str, object]] = []
    for v in cache.values():
        p = Path(v["path"]).resolve()
        editable = (p.parent == root_resolved) or (root_resolved in p.parents and p.parent.parent == root_resolved)
        slug = p.parent.name if p.name == "SKILL.md" else p.stem
        vp = (v.get("plugin") or "").strip().lower()
        items.append({
            "name": v["name"],
            "slug": slug,
            "description": v["description"],
            "plugin": vp,
            "enabled": not (vp and vp in dis),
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
    with _SKILLS_LOCK:
        root_resolved = SKILLS_DIR.resolve()
        raw_dir = root_resolved / slug
        if raw_dir.is_symlink():
            raise ValueError("invalid skill path")
        skill_dir = raw_dir.resolve()
        if skill_dir.parent != root_resolved:
            raise ValueError("invalid skill path")
        skill_dir.mkdir(parents=True, exist_ok=True)
        target_md = skill_dir / "SKILL.md"
        if target_md.is_symlink():
            raise ValueError("invalid skill path")
        if target_md.exists() and target_md.resolve().parent != skill_dir:
            raise ValueError("invalid skill path")
        md = (
            f"---\n"
            f"name: {slug}\n"
            f"description: {json.dumps(clean_desc, ensure_ascii=False)}\n"
            f"---\n\n"
            f"{clean_body}\n"
        )
        tmp_md = skill_dir / ".SKILL.md.tmp"
        tmp_md.write_text(md, encoding="utf-8")
        os.replace(tmp_md, target_md)
        commit_sha = _git_commit_skill(f"skills: save {slug}")
        load()
    out: dict[str, object] = {
        "name": slug,
        "slug": slug,
        "description": clean_desc,
        "body": clean_body,
        "editable": True,
    }
    if commit_sha:
        out["commit"] = commit_sha
    return out


def delete_skill(name: str) -> bool:
    with _SKILLS_LOCK:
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
            slug = p.stem
        elif root_resolved in p.parents and p.parent.parent == root_resolved:
            slug = p.parent.name
            shutil.rmtree(p.parent, ignore_errors=False)
        else:
            return False
        _git_commit_skill(f"skills: delete {slug}")
        load()
        return True


def skill_history(name: str = "", limit: int = 20) -> list[dict[str, str]]:
    """Return git commit history for SKILLS_DIR or a specific skill slug."""
    root = SKILLS_DIR.resolve()
    if not (root / ".git").exists():
        return []
    lim = max(1, min(100, int(limit or 20)))
    args = ["log", f"-n{lim}", "--format=%H%x1f%aI%x1f%s"]
    clean_name = (name or "").strip().lower()
    if clean_name:
        if not _SLUG_RE.fullmatch(clean_name):
            raise ValueError("invalid skill name")
        args.extend(["--", f"{clean_name}/SKILL.md"])
    res = _run_git(args, cwd=root)
    if res is None or res.returncode != 0:
        return []
    entries: list[dict[str, str]] = []
    for line in res.stdout.splitlines():
        parts = line.split("\x1f", 2)
        if len(parts) == 3:
            entries.append({"sha": parts[0], "date": parts[1], "message": parts[2]})
    return entries


def rollback_skill(name: str, rev: str) -> dict[str, object]:
    """Restore `<slug>/SKILL.md` from commit SHA `rev` and commit the rollback."""
    slug = (name or "").strip().lower()
    if not _SLUG_RE.fullmatch(slug):
        raise ValueError("skill name must match ^[a-z0-9][a-z0-9_-]{1,48}$")
    clean_rev = (rev or "").strip().lower()
    if not _REV_RE.fullmatch(clean_rev):
        raise ValueError("revision must be a 7-40 hex commit SHA")
    with _SKILLS_LOCK:
        root = SKILLS_DIR.resolve()
        if not (root / ".git").exists():
            raise FileNotFoundError("skills git history is not initialized")
        rel_file = f"{slug}/SKILL.md"
        chk = _run_git(["cat-file", "-e", f"{clean_rev}:{rel_file}"], cwd=root)
        if chk is None or chk.returncode != 0:
            raise FileNotFoundError(f"skill {slug!r} not found at revision {clean_rev}")
        co = _run_git(["checkout", clean_rev, "--", rel_file], cwd=root)
        if co is None or co.returncode != 0:
            err = (co.stderr if co else "") or "git checkout failed"
            raise RuntimeError(err.strip())
        commit_sha = _git_commit_skill(f"skills: rollback {slug} to {clean_rev[:7]}")
        load()
        item = _cache.get(slug)
        if not item:
            for val in _cache.values():
                if Path(val["path"]).parent.name == slug:
                    item = val
                    break
    out: dict[str, object] = {
        "name": item["name"] if item else slug,
        "slug": slug,
        "description": item["description"] if item else slug,
        "body": str(item["body"]).strip() if item else "",
        "editable": True,
        "rolled_back_to": clean_rev,
    }
    if commit_sha:
        out["commit"] = commit_sha
    return out


def _validate_subtree_url(repo_url: str) -> str:
    clean = (repo_url or "").strip()
    if not clean or clean.startswith("-"):
        raise ValueError("invalid subtree repository url")
    low = clean.lower()
    if low.startswith(("https://", "http://", "file://")):
        return clean
    cand = Path(clean)
    if cand.exists():
        return str(cand.resolve())
    raise ValueError("subtree repository must be https://, http://, file://, or an existing local path")


def import_subtree(prefix: str, repo_url: str, ref: str = "main", *, update: bool = False) -> dict[str, object]:
    """Import or update a skill pack into SKILLS_DIR/<prefix> via `git subtree`."""
    slug = (prefix or "").strip().lower()
    if not _SLUG_RE.fullmatch(slug):
        raise ValueError("prefix must match ^[a-z0-9][a-z0-9_-]{1,48}$")
    clean_ref = (ref or "main").strip()
    if clean_ref.startswith("-") or not _REF_RE.fullmatch(clean_ref):
        raise ValueError("invalid git ref")
    clean_url = _validate_subtree_url(repo_url)
    with _SKILLS_LOCK:
        if not ensure_git_repo():
            raise RuntimeError("git is unavailable or MIYORI_SKILLS_GIT is disabled")
        root = SKILLS_DIR.resolve()
        action = "pull" if update else "add"
        res = _run_git(
            ["subtree", action, f"--prefix={slug}", clean_url, clean_ref, "--squash"],
            cwd=root,
        )
        if res is None or res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip() if res else "git subtree failed"
            raise RuntimeError(err)
        head = _run_git(["rev-parse", "HEAD"], cwd=root)
        load()
        return {
            "ok": True,
            "action": action,
            "prefix": slug,
            "ref": clean_ref,
            "commit": head.stdout.strip() if head and head.returncode == 0 else "",
            "skills": index(),
        }


def read(name: str) -> str:
    ensure()
    cache = _cache
    item = cache.get(name)
    if not item:
        low = name.lower()
        for key, val in cache.items():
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
    by_name = {it["name"]: it for it in all_items}
    prioritized: list[dict[str, str]] = []
    seen: set[str] = set()
    for pname in PRIORITY_SKILLS:
        if pname in by_name and pname not in seen:
            prioritized.append(by_name[pname])
            seen.add(pname)
    for it in all_items:
        if it["name"] not in seen:
            prioritized.append(it)
            seen.add(it["name"])
    items = prioritized[:cap]
    lines = ["Available skills (read the body with skill_read when needed):"]
    for it in items:
        desc = " ".join((it["description"] or "").split())
        if len(desc) > desc_max:
            desc = desc[: desc_max - 1].rstrip() + "…"
        lines.append(f"- {it['name']}: {desc}" if desc else f"- {it['name']}")
    if len(all_items) > len(items):
        lines.append(
            f"... (+{len(all_items) - len(items)} more skills; call skill_list to browse) — filter via query='...' or plugin='...'"
        )
    pack_counts: dict[str, int] = {}
    for it in all_items:
        p = (it.get("plugin") or "").strip()
        if p:
            pack_counts[p] = pack_counts.get(p, 0) + 1
    if pack_counts:
        summary = ", ".join(f"{k} ({v})" for k, v in sorted(pack_counts.items()))
        lines.append(f"Plugin packs: {summary}")
    return "\n".join(lines)
