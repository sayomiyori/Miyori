#!/usr/bin/env python3
"""Export and apply Skills + Plugins + Design References + MCP Library bundles for Miyori Studio.

Usage:
  python bin/miyori-library-import.py --export-bundle E:\\Work\\Temp\\miyori-library-bundle.tar.gz
  python bin/miyori-library-import.py --apply-bundle /tmp/miyori-library-bundle.tar.gz --workspace /srv/models/miyori-workspaces
"""
from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build"}
_ALLOWED_EXTS = {
    ".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv", ".py", ".sh",
    ".js", ".mjs", ".ts", ".html", ".css", ".svg", ".jinja",
}
_SECRET_VALUE_RE = re.compile(
    r"(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}|"
    r"sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|AIzaSy[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,})"
)
_SENSITIVE_KEY_RE = re.compile(
    r"(pass(word|phrase)?|secret|token|api[_-]?key|auth(orization)?|cookie|credential|private[_-]?key)",
    re.IGNORECASE,
)
_INLINE_AUTH_VAL_RE = re.compile(r"^\s*(?:Bearer|Basic|Token)\s+\S+", re.IGNORECASE)
_ENV_PLACEHOLDER_RE = re.compile(r"^(?:(?:Bearer|Basic|Token)\s+)?\$\{[A-Za-z_][A-Za-z0-9_]*\}$")
_MAX_ASSET_BYTES = 512 * 1024
_MAX_BUNDLE_BYTES = 64 * 1024 * 1024
_MAX_BUNDLE_MEMBERS = 5000

_PLUGIN_DESCRIPTIONS: dict[str, tuple[str, list[str]]] = {
    "agy-powertools": ("Branching and external subagent delegation tools", []),
    "awesome-design-md": ("134 real-world brand DESIGN.md design systems & tokens", []),
    "awwwards-skills": ("Awwwards site inspiration, motion study, Atlas & recreation workflows", ["awwwards"]),
    "claude-seo": ("Full-stack SEO/GEO/SXO/schema/sitemap/ecommerce/agentic audit suite (30 skills)", []),
    "context-mode": ("Context compaction & session diagnostics skills", ["context-mode"]),
    "custom-splash": ("UI splash customization helper", []),
    "fast-anything": ("Multi-language profiling, optimization & benchmarking skills", ["fast-anything"]),
    "figma": ("Figma Design, FigJam, Slides, Code Connect, Shaders & Motion workflows", ["figma"]),
    "migrated-settings": ("Core engineering, frontend, backend, 1C, docs, PDF, QA, security & motion skills", ["files", "serena", "github", "gitlab", "hardpro-ssh"]),
    "mobbin": ("Mobbin UI pattern search & plain-writing UX audits", ["mobbin"]),
    "modern-web-guidance": ("Modern web & Chrome extension engineering guidance", []),
    "ponytail": ("Minimal-diff senior engineering & codebase audit/review skills", []),
    "studio-curated": ("Curated creative, taste, and recent-30-days research skills", []),
    "subframe": ("Subframe UI canvas & design component MCP integration", ["subframe"]),
    "tokeneconomizer": ("Token & micro-skill efficiency tooling", []),
    "unslop-anything": ("Design & code anti-slop quality audit", []),
    "web-quality-skills": ("WCAG 2.2 accessibility, Core Web Vitals, performance & SEO audits", ["playwright"]),
}


def _clean_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower()).strip("-")
    if not _SLUG_RE.fullmatch(slug):
        slug = re.sub(r"[^a-z0-9_-]+", "-", slug)[:48].strip("-")
    return slug


def _inject_plugin_front_matter(text: str, plugin_id: str, slug: str, remote_design_dir: str) -> str:
    body = text.replace("E:\\Work\\Tools\\awesome-design-md\\design-md", remote_design_dir)
    body = body.replace("E:/Work/Tools/awesome-design-md/design-md", remote_design_dir)
    if not body.startswith("---"):
        return f"---\nname: {slug}\nplugin: {plugin_id}\n---\n\n{body}"
    end = body.find("\n---", 3)
    if end < 0:
        return f"---\nname: {slug}\nplugin: {plugin_id}\n---\n\n{body}"
    head = body[3:end]
    rest = body[end:]
    head_lines = [ln for ln in head.splitlines() if not ln.strip().startswith("plugin:")]
    head_lines.append(f"plugin: {plugin_id}")
    return "---" + "\n".join(head_lines) + rest


def _add_bytes_to_tar(tar: tarfile.TarFile, arcname: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=arcname.replace("\\", "/"))
    info.size = len(data)
    info.mode = 0o644
    tar.addfile(info, io.BytesIO(data))


def _scrub_url(raw: str) -> str:
    s = raw.strip()
    if not s:
        return s
    try:
        sp = urlsplit(s)
    except ValueError:
        return _SECRET_VALUE_RE.sub("", s)
    netloc = sp.netloc
    if "@" in netloc:
        userinfo, _, hostport = netloc.rpartition("@")
        if not _ENV_PLACEHOLDER_RE.fullmatch(userinfo):
            netloc = hostport
    query = sp.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        cleaned_pairs: list[tuple[str, str]] = []
        for k, v in pairs:
            if (
                v
                and not _ENV_PLACEHOLDER_RE.fullmatch(v.strip())
                and (_SENSITIVE_KEY_RE.search(k) or k.lower() in ("key", "auth") or _SECRET_VALUE_RE.search(v))
            ):
                cleaned_pairs.append((k, ""))
            else:
                cleaned_pairs.append((k, v))
        query = urlencode(cleaned_pairs)
    out = urlunsplit((sp.scheme, netloc, sp.path, query, sp.fragment))
    return _SECRET_VALUE_RE.sub("", out)


def _is_secret_flag(flag: str) -> bool:
    return flag == "-p" or bool(_SENSITIVE_KEY_RE.search(flag.lstrip("-")))


def _scrub_mcp_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Strip non-${VAR} secret literals from auth/headers/env/args/url before exporting a bundle."""
    cleaned = json.loads(json.dumps(spec))
    for section in ("auth", "headers", "env"):
        block = cleaned.get(section)
        if isinstance(block, dict):
            for k, v in list(block.items()):
                if not isinstance(v, str) or not v.strip():
                    continue
                sv = v.strip()
                if _ENV_PLACEHOLDER_RE.fullmatch(sv):
                    continue
                if (
                    section == "auth"
                    or _SENSITIVE_KEY_RE.search(str(k))
                    or _SECRET_VALUE_RE.search(sv)
                    or (section == "headers" and _INLINE_AUTH_VAL_RE.match(sv))
                ):
                    block[k] = ""
        elif isinstance(block, str) and block.strip() and not _ENV_PLACEHOLDER_RE.fullmatch(block.strip()):
            cleaned[section] = ""
    if isinstance(cleaned.get("url"), str) and cleaned["url"].strip():
        cleaned["url"] = _scrub_url(cleaned["url"])
    raw_args = cleaned.get("args")
    if isinstance(raw_args, list):
        new_args: list[Any] = []
        expect_secret_val = False
        for item in raw_args:
            if not isinstance(item, str):
                expect_secret_val = False
                new_args.append(item)
                continue
            sv = item.strip()
            if expect_secret_val:
                expect_secret_val = False
                if sv and not _ENV_PLACEHOLDER_RE.fullmatch(sv):
                    new_args.append("")
                else:
                    new_args.append(item)
                continue
            if sv.startswith("-") and "=" in sv:
                flag, _, val = item.partition("=")
                if (
                    _is_secret_flag(flag.strip())
                    or _SECRET_VALUE_RE.search(val)
                    or _INLINE_AUTH_VAL_RE.match(val)
                ) and val.strip() and not _ENV_PLACEHOLDER_RE.fullmatch(val.strip()):
                    new_args.append(f"{flag}=")
                else:
                    new_args.append(item)
                continue
            if sv.startswith("-") and _is_secret_flag(sv):
                expect_secret_val = True
                new_args.append(item)
                continue
            if sv.lower().startswith(("http://", "https://")):
                new_args.append(_scrub_url(item))
                continue
            if (_SECRET_VALUE_RE.search(sv) or _INLINE_AUTH_VAL_RE.match(sv)) and not _ENV_PLACEHOLDER_RE.fullmatch(sv):
                new_args.append("")
                continue
            new_args.append(item)
        cleaned["args"] = new_args
    return cleaned


def _default_mcp_library() -> dict[str, Any]:
    """Return merged MCP servers catalog: 6 core gVisor HTTP sidecars + 12 opt-in library connectors."""
    base_cfg_path = ROOT / "config" / "mcp" / "servers.json"
    base_servers: dict[str, Any] = {}
    if base_cfg_path.is_file():
        try:
            raw_servers = dict((json.loads(base_cfg_path.read_text(encoding="utf-8")).get("servers") or {}))
            base_servers = {
                k: (_scrub_mcp_spec(v) if isinstance(v, dict) else v)
                for k, v in raw_servers.items()
            }
        except (OSError, ValueError):
            base_servers = {}

    # Keep Miyori's 6 core gVisor Streamable-HTTP sidecars active by default.
    for core_name in ("browser-fast", "docs", "comfy", "onec", "media", "shell", "eis"):
        if core_name in base_servers and isinstance(base_servers[core_name], dict):
            base_servers[core_name]["disabled"] = False
            base_servers[core_name].setdefault("plugin", "miyori-core")

    library_extras: dict[str, dict[str, Any]] = {
        "files": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "migrated-settings",
            "command": "mcp-server-filesystem",
            "args": ["/workspace"],
            "purpose": "Official MCP filesystem server scoped to workspace",
            "timeout_ms": 30000,
        },
        "browser": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "web-quality-skills",
            "command": "npx",
            "args": ["-y", "@playwright/mcp@0.0.86", "--headless"],
            "purpose": "Full Playwright Chromium browser (opt-in; prefer browser-fast for low token overhead)",
            "timeout_ms": 60000,
        },
        "awwwards": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "awwwards-skills",
            "command": "awwwards-mcp",
            "args": [],
            "purpose": "Awwwards inspiration, design tokens & site capture tools",
            "timeout_ms": 60000,
        },
        "fast-anything": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "fast-anything",
            "command": "fast-anything",
            "args": ["mcp"],
            "purpose": "Performance profiling & optimization diagnostics",
            "timeout_ms": 60000,
        },
        "context-mode": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "context-mode",
            "command": "context-mode",
            "args": ["--agent", "miyori"],
            "purpose": "Context indexing & sandboxed execution helper",
            "timeout_ms": 60000,
        },
        "serena": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "migrated-settings",
            "command": "serena",
            "args": ["start-mcp-server", "--context=codex", "--project-from-cwd"],
            "purpose": "LSP-backed semantic symbol search & refactoring (requires serena CLI on PATH)",
            "timeout_ms": 60000,
        },
        "github": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "migrated-settings",
            "command": "mcp-server-github",
            "args": [],
            "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_PERSONAL_ACCESS_TOKEN}"},
            "env_required": ["GITHUB_PERSONAL_ACCESS_TOKEN"],
            "purpose": "GitHub repositories, PRs, issues & code search",
            "timeout_ms": 60000,
        },
        "gitlab": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "migrated-settings",
            "command": "mcp-gitlab",
            "args": [],
            "env": {
                "GITLAB_PERSONAL_ACCESS_TOKEN": "${GITLAB_PERSONAL_ACCESS_TOKEN}",
                "GITLAB_API_URL": "${GITLAB_API_URL}",
            },
            "env_required": ["GITLAB_PERSONAL_ACCESS_TOKEN", "GITLAB_API_URL"],
            "purpose": "GitLab repositories, MRs & CI pipelines",
            "timeout_ms": 60000,
        },
        "hardpro-ssh": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "migrated-settings",
            "command": "ssh-mcp-server",
            "args": [
                "--host", "${HARDPRO_SSH_HOST}",
                "--port", "${HARDPRO_SSH_PORT}",
                "--username", "${HARDPRO_SSH_USER}",
                "--password", "${HARDPRO_SSH_PASSWORD}",
                "--transport-mode", "exec",
            ],
            "env_required": ["HARDPRO_SSH_HOST", "HARDPRO_SSH_USER", "HARDPRO_SSH_PASSWORD"],
            "purpose": "HARD-PRO remote storefront host via SSH (credentials from env only)",
            "timeout_ms": 60000,
        },
        "figma": {
            "transport": "streamable-http",
            "disabled": True,
            "plugin": "figma",
            "url": "https://mcp.figma.com/mcp",
            "auth": "Bearer ${FIGMA_ACCESS_TOKEN}",
            "env_required": ["FIGMA_ACCESS_TOKEN"],
            "purpose": "Figma Design, Variables & Code Connect remote MCP",
            "timeout_ms": 60000,
        },
        "mobbin": {
            "transport": "streamable-http",
            "disabled": True,
            "plugin": "mobbin",
            "url": "https://api.mobbin.com/mcp",
            "auth": "Bearer ${MOBBIN_API_KEY}",
            "env_required": ["MOBBIN_API_KEY"],
            "purpose": "Mobbin mobile & web UI pattern reference search",
            "timeout_ms": 60000,
        },
        "subframe": {
            "transport": "streamable-http",
            "disabled": True,
            "plugin": "subframe",
            "url": "https://mcp.subframe.com/mcp",
            "auth": "Bearer ${SUBFRAME_API_KEY}",
            "env_required": ["SUBFRAME_API_KEY"],
            "purpose": "Subframe component & page design MCP",
            "timeout_ms": 60000,
        },
        "onec-desktop-com": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "migrated-settings",
            "unsupported_platform": "windows-device",
            "purpose": "Windows-only 1C V83 COM/Designer bridge (use core 'onec' :9103 or miyori-device.py on Windows)",
        },
        "blender-desktop": {
            "transport": "stdio",
            "disabled": True,
            "plugin": "migrated-settings",
            "unsupported_platform": "windows-device",
            "purpose": "Windows desktop Blender GUI bridge (connect via miyori-device.py when Blender is open)",
        },
    }

    merged = dict(base_servers)
    for k, v in library_extras.items():
        if k not in merged or k in ("files", "browser"):
            merged[k] = v
    return {
        "version": 1,
        "servers": merged,
    }


def export_bundle(
    out_path: Path,
    *,
    plugins_root: Path | None = None,
    extra_sources: list[tuple[str, Path]] | None = None,
    design_md_dir: Path | None = None,
    remote_design_dir: str = "/srv/models/miyori-workspaces/references/awesome-design-md",
) -> dict[str, Any]:
    """Package skills, plugin catalog, DESIGN.md references, and sanitized MCP catalog into a .tar.gz."""
    default_plugins = Path(
        os.environ.get("MIYORI_IMPORT_PLUGINS_DIR") or (Path.home() / ".gemini" / "config" / "plugins")
    )
    default_design = Path(
        os.environ.get("MIYORI_IMPORT_DESIGN_DIR") or (ROOT.parent / "Tools" / "awesome-design-md" / "design-md")
    )
    p_root = plugins_root if plugins_root is not None else default_plugins
    if extra_sources is None:
        tools_root = Path(os.environ.get("MIYORI_IMPORT_TOOLS_DIR") or (ROOT.parent / "Tools"))
        extra_sources = [
            ("awwwards-skills", tools_root / "awwwards-skills" / "skills"),
            ("modern-web-guidance", tools_root / "modern-web-guidance"),
            ("studio-curated", Path.home() / ".agents" / "skills"),
        ]
    d_dir = design_md_dir if design_md_dir is not None else default_design

    seen_skills: dict[str, str] = {}
    plugin_skills: dict[str, list[str]] = {}
    out_path.parent.mkdir(parents=True, exist_ok=True)

    sources: list[tuple[str, Path]] = []
    if p_root.is_dir():
        for pdir in sorted(p_root.iterdir()):
            if pdir.is_dir():
                sources.append((_clean_slug(pdir.name), pdir))
    for pid, sdir in extra_sources:
        if sdir.is_dir():
            sources.append((_clean_slug(pid), sdir))

    brand_count = 0
    with tarfile.open(out_path, "w:gz") as tar:
        for plugin_id, src_dir in sources:
            if not plugin_id:
                continue
            plugin_skills.setdefault(plugin_id, [])
            for skill_md in sorted(src_dir.rglob("SKILL.md")):
                if any(part in _SKIP_DIRS or part == ".system" for part in skill_md.parts):
                    continue
                skill_folder = skill_md.parent
                raw_slug = skill_folder.name
                slug = _clean_slug(raw_slug)
                if not slug or slug in seen_skills:
                    continue
                seen_skills[slug] = plugin_id
                plugin_skills[plugin_id].append(slug)

                raw_md = skill_md.read_text(encoding="utf-8", errors="replace")
                if _SECRET_VALUE_RE.search(raw_md):
                    raw_md = _SECRET_VALUE_RE.sub("[REDACTED]", raw_md)
                patched_md = _inject_plugin_front_matter(raw_md, plugin_id, slug, remote_design_dir)
                _add_bytes_to_tar(tar, f"skills/{slug}/SKILL.md", patched_md.encode("utf-8"))

                for child in sorted(skill_folder.rglob("*")):
                    if not child.is_file() or child == skill_md:
                        continue
                    if any(part in _SKIP_DIRS for part in child.parts):
                        continue
                    low_name = child.name.lower()
                    if low_name.startswith(".env") or "secret" in low_name or "credential" in low_name:
                        continue
                    if child.suffix.lower() not in _ALLOWED_EXTS:
                        continue
                    if child.stat().st_size > _MAX_ASSET_BYTES:
                        continue
                    rel_child = child.relative_to(skill_folder).as_posix()
                    content = child.read_bytes()
                    if _SECRET_VALUE_RE.search(content.decode("utf-8", errors="ignore")):
                        continue
                    _add_bytes_to_tar(tar, f"skills/{slug}/{rel_child}", content)

        if d_dir.is_dir():
            for ref in sorted(d_dir.rglob("*")):
                if not ref.is_file() or any(part in _SKIP_DIRS for part in ref.parts):
                    continue
                if ref.suffix.lower() not in (".md", ".json", ".txt") or ref.stat().st_size > _MAX_ASSET_BYTES:
                    continue
                rel_ref = ref.relative_to(d_dir).as_posix()
                _add_bytes_to_tar(tar, f"references/awesome-design-md/{rel_ref}", ref.read_bytes())
                if ref.name.upper() == "DESIGN.MD":
                    brand_count += 1

        mcp_lib = _default_mcp_library()
        _add_bytes_to_tar(
            tar,
            "mcp/servers.json",
            (json.dumps(mcp_lib, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )

        # Include plugin entries for all plugins that contributed skills or MCPs.
        for pid, (_desc, mcps) in _PLUGIN_DESCRIPTIONS.items():
            if pid not in plugin_skills and mcps:
                plugin_skills[pid] = []
        plugins_catalog = {
            "version": 1,
            "plugins": [
                {
                    "id": pid,
                    "name": pid,
                    "description": _PLUGIN_DESCRIPTIONS.get(pid, ("Imported plugin pack", []))[0],
                    "skills_count": len(sorted(set(s_list))),
                    "skills": sorted(set(s_list)),
                    "mcp_servers": _PLUGIN_DESCRIPTIONS.get(pid, ("", []))[1],
                }
                for pid, s_list in sorted(plugin_skills.items())
            ],
        }
        _add_bytes_to_tar(
            tar,
            "plugins/catalog.json",
            (json.dumps(plugins_catalog, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )

    return {
        "ok": True,
        "bundle": str(out_path),
        "skills_exported": len(seen_skills),
        "plugins_exported": len(plugin_skills),
        "brand_designs_exported": brand_count,
        "mcp_servers_exported": len(mcp_lib["servers"]),
    }


def apply_bundle(bundle_path: Path, workspace_dir: Path, *, git_commit: bool = True) -> dict[str, Any]:
    """Safely extract exported bundle into Miyori workspace (traversal-guarded)."""
    ws = workspace_dir.resolve()
    ws.mkdir(parents=True, exist_ok=True)
    skills_count = 0
    brand_count = 0
    existing_mcp_servers: dict[str, Any] = {}
    mcp_dst = ws / "mcp" / "servers.json"
    if mcp_dst.is_file():
        try:
            existing_mcp_servers = dict(json.loads(mcp_dst.read_text(encoding="utf-8")).get("servers") or {})
        except (OSError, ValueError):
            existing_mcp_servers = {}

    total_bytes = 0
    member_count = 0
    with tarfile.open(bundle_path, "r:gz") as tar:
        for member in tar:
            member_count += 1
            if member_count > _MAX_BUNDLE_MEMBERS:
                raise ValueError(f"bundle exceeds max member limit ({_MAX_BUNDLE_MEMBERS})")
            if not member.isfile() or member.issym() or member.islnk():
                continue
            if member.size < 0 or member.size > _MAX_ASSET_BYTES:
                raise ValueError(f"archive member exceeds size limit ({_MAX_ASSET_BYTES} bytes): {member.name}")
            raw_name = member.name or ""
            if not raw_name or "\\" in raw_name or "\x00" in raw_name:
                raise ValueError(f"unsafe archive path: {raw_name!r}")
            rel = Path(raw_name)
            if not rel.parts or rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"unsafe archive path: {member.name}")
            if rel.parts[0] not in ("skills", "plugins", "references", "mcp"):
                raise ValueError(f"unexpected top-level archive dir: {member.name}")
            target = (ws / rel).resolve()
            if ws not in target.parents:
                raise ValueError(f"archive escape attempt: {member.name}")
            fobj = tar.extractfile(member)
            if fobj is None:
                continue
            data = fobj.read(_MAX_ASSET_BYTES + 1)
            if len(data) > _MAX_ASSET_BYTES:
                raise ValueError(f"archive member exceeds size limit ({_MAX_ASSET_BYTES} bytes): {member.name}")
            total_bytes += len(data)
            if total_bytes > _MAX_BUNDLE_BYTES:
                raise ValueError(f"bundle exceeds total extracted size limit ({_MAX_BUNDLE_BYTES} bytes)")
            if rel.as_posix() == "mcp/servers.json":
                incoming = json.loads(data.decode("utf-8"))
                inc_servers = dict(incoming.get("servers") or {})
                for k, old_spec in existing_mcp_servers.items():
                    if not isinstance(old_spec, dict):
                        continue
                    if k not in inc_servers:
                        inc_servers[k] = old_spec
                        continue
                    if "disabled" in old_spec:
                        inc_servers[k]["disabled"] = bool(old_spec["disabled"])
                    if old_spec.get("url") and not inc_servers[k].get("url"):
                        inc_servers[k]["url"] = old_spec["url"]
                incoming["servers"] = inc_servers
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(incoming, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if os.name != "nt":
                    os.chmod(target, 0o600)
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            if rel.parts[0] == "skills" and rel.name == "SKILL.md":
                skills_count += 1
            elif rel.parts[0] == "references" and rel.name.upper() == "DESIGN.MD":
                brand_count += 1

    plugins_count = 0
    cat_path = ws / "plugins" / "catalog.json"
    if cat_path.is_file():
        plugins_count = len((json.loads(cat_path.read_text(encoding="utf-8")).get("plugins") or []))

    if git_commit and (ws / "skills").is_dir():
        sdir = ws / "skills"
        try:
            if not (sdir / ".git").exists():
                subprocess.run(["git", "init"], cwd=str(sdir), capture_output=True, check=False, timeout=20)
            subprocess.run(["git", "config", "user.name", "Miyori Skills"], cwd=str(sdir), capture_output=True, check=False)
            subprocess.run(["git", "config", "user.email", "skills@miyori.local"], cwd=str(sdir), capture_output=True, check=False)
            subprocess.run(["git", "add", "-A"], cwd=str(sdir), capture_output=True, check=False, timeout=30)
            subprocess.run(
                ["git", "commit", "-m", "skills: import library bundle"],
                cwd=str(sdir),
                capture_output=True,
                check=False,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    mcp_total = 0
    if mcp_dst.is_file():
        mcp_total = len((json.loads(mcp_dst.read_text(encoding="utf-8")).get("servers") or {}))

    return {
        "ok": True,
        "workspace": str(ws),
        "skills_imported": skills_count,
        "plugins_imported": plugins_count,
        "brand_designs_imported": brand_count,
        "mcp_servers_total": mcp_total,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export or apply Miyori Skills/Plugins/MCP library bundle")
    parser.add_argument("--export-bundle", type=Path, help="Output .tar.gz path")
    parser.add_argument("--apply-bundle", type=Path, help="Input .tar.gz bundle to extract")
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path(os.environ.get("MIYORI_WORKSPACE", Path.home() / "miyori" / "workspace")),
        help="Target Miyori workspace directory",
    )
    parser.add_argument("--plugins-dir", type=Path, default=None, help="Override plugins directory for export")
    parser.add_argument("--design-dir", type=Path, default=None, help="Override DESIGN.md directory for export")
    parser.add_argument("--no-git", action="store_true", help="Skip git commit in workspace/skills")
    args = parser.parse_args(argv)
    if args.export_bundle:
        res = export_bundle(
            args.export_bundle,
            plugins_root=args.plugins_dir,
            design_md_dir=args.design_dir,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.apply_bundle:
        res = apply_bundle(args.apply_bundle, args.workspace, git_commit=not args.no_git)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
