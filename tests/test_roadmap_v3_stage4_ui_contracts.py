"""Roadmap v3 Stage 4 UI & proxy contract tests:
- CatalogStatus no arrows, no underline, http(s) URL guard
- proxy.ts single-decode pathname validation allowing literal % filenames
- agent/ui.html live delta streaming, CRLF/EOF flush, r.ok guards, mobile visibility:hidden
- WCAG 2.2 AA >= 4.5:1 accent contrast on adjusted Rudex themes
- Key state-safety contracts across ArtifactDrawer, MermaidBlock, ImageAnnotatorModal,
  OfficePreview, ApprovalDialog, AppShell, ChatView, SettingsDialog, CreateStudioView, clipboard.
"""
from __future__ import annotations

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent


def _relative_luminance(hex_color: str) -> float:
    clean = hex_color.strip().lstrip("#")
    assert len(clean) == 6
    vals = []
    for i in (0, 2, 4):
        c = int(clean[i : i + 2], 16) / 255.0
        vals.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def test_catalog_status_no_arrows_no_underline_and_http_guard() -> None:
    src = (ROOT / "web/src/components/CatalogStatus.tsx").read_text(encoding="utf-8")
    assert "ArrowUpRight" not in src
    assert "underline" not in src
    assert "/^https?:\\/\\//i.test(" in src


def test_rudex_themes_wcag_aa_accent_contrast() -> None:
    src = (ROOT / "web/src/lib/rudex-themes.ts").read_text(encoding="utf-8")
    theme_blocks = re.findall(r"\{\s*id:\s*\"([^\"]+)\"[\s\S]*?\n\s*\},", src)
    assert len(theme_blocks) >= 10
    for theme_id in ("claude-light", "codex-light", "nordic-ice", "opencode-light", "miyori-dark"):
        m = re.search(rf'id:\s*"{re.escape(theme_id)}"([\s\S]*?)\n\s*\}},', src)
        assert m, f"missing theme {theme_id}"
        block = m.group(1)
        accent = re.search(r'accent:\s*"(#[0-9a-fA-F]{6})"', block)
        surface = re.search(r'surface:\s*"(#[0-9a-fA-F]{6})"', block)
        surface2 = re.search(r'surface2:\s*"(#[0-9a-fA-F]{6})"', block)
        accent_soft = re.search(r'accentSoft:\s*"(#[0-9a-fA-F]{6})"', block)
        assert accent and surface and surface2 and accent_soft
        for bg_name, bg_hex in (
            ("surface", surface.group(1)),
            ("surface2", surface2.group(1)),
            ("accentSoft", accent_soft.group(1)),
        ):
            ratio = _contrast_ratio(accent.group(1), bg_hex)
            assert ratio >= 4.5, f"{theme_id} accent {accent.group(1)} on {bg_name} {bg_hex} has ratio {ratio:.2f}"


def test_proxy_single_decode_allows_percent_filenames_while_blocking_traversal() -> None:
    src = (ROOT / "web/src/lib/proxy.ts").read_text(encoding="utf-8")
    assert "incomingUrl.pathname.split(\"/\")" in src
    # Must not call decodeURIComponent directly on already-decoded pathParts seg
    assert "for (const seg of pathParts)" in src
    after_pathparts = src.split("for (const seg of pathParts)", 1)[1].split("const base =", 1)[0]
    assert "decodeURIComponent" not in after_pathparts
    assert 'singleDecoded.includes("..")' in src or 'singleDecoded === ".."' in src


def test_fallback_agent_ui_streaming_eof_and_error_guards() -> None:
    html = (ROOT / "agent/ui.html").read_text(encoding="utf-8")
    assert "assistant_delta" in html
    assert "reasoning_delta" in html
    assert "tool_prepare" in html
    assert r"/\r?\n\r?\n/" in html
    assert "dec.decode()" in html
    assert "visibility:hidden" in html
    assert "openSessionSeq" in html
    assert "if (!r.ok)" in html


def test_stage4_critical_component_safety_contracts() -> None:
    drawer = (ROOT / "web/src/components/ArtifactDrawer.tsx").read_text(encoding="utf-8")
    assert "refreshSeqRef" in drawer
    assert "confirmDiscardIfDirty" in drawer
    assert "diskUpdateNotice" in drawer

    mermaid = (ROOT / "web/src/components/MermaidBlock.tsx").read_text(encoding="utf-8")
    assert mermaid.count('setSvg("")') >= 2

    annotator = (ROOT / "web/src/components/ImageAnnotatorModal.tsx").read_text(encoding="utf-8")
    assert "MAX_CANVAS_EDGE = 2048" in annotator
    assert "MAX_UNDO_SNAPSHOTS" in annotator
    assert "let cancelled = false" in annotator

    office = (ROOT / "web/src/components/OfficePreview.tsx").read_text(encoding="utf-8")
    assert "tabIndex={isActive ? 0 : -1}" in office
    assert 'scope={ri === 0 ? "col" : undefined}' in office
    assert "<h2 key={idx}" in office

    approval = (ROOT / "web/src/components/ApprovalDialog.tsx").read_text(encoding="utf-8")
    assert "stopImmediatePropagation" in approval
    assert 'addEventListener("keydown", onCaptureKey, true)' in approval

    shell = (ROOT / "web/src/components/AppShell.tsx").read_text(encoding="utf-8")
    stream_hook = (ROOT / "web/src/hooks/useChatStream.ts").read_text(encoding="utf-8")
    shell_and_stream = shell + "\n" + stream_hook
    assert "document.hidden" in shell
    assert "handleToggleEphemeralChat" in shell
    assert "if (isRunning || isCompacting)" in shell_and_stream

    chat = (ROOT / "web/src/components/ChatView.tsx").read_text(encoding="utf-8")
    assert "voiceStartingRef" in chat
    assert "voiceCancelledRef" in chat
    assert "disabled={!isAdmin}" in chat
    assert "URL.revokeObjectURL(speakBlobUrlRef.current)" in chat

    settings_dir = ROOT / "web/src/components/settings"
    settings_parts = [(ROOT / "web/src/components/SettingsDialog.tsx").read_text(encoding="utf-8")]
    if settings_dir.is_dir():
        for p in sorted(settings_dir.glob("*.tsx")):
            settings_parts.append(p.read_text(encoding="utf-8"))
    settings = "\n".join(settings_parts)
    assert "e.defaultPrevented" in settings
    assert "setPromptModelId(selectable[0].id)" in settings
    assert "currentTabMatches" in settings

    studio = (ROOT / "web/src/components/CreateStudioView.tsx").read_text(encoding="utf-8")
    assert "seedRaw" in studio
    assert 'htmlFor="studio-frames"' in studio
    assert 'htmlFor="studio-scale"' in studio
    assert 'className="sr-only"' in studio

    clip = (ROOT / "web/src/lib/clipboard.ts").read_text(encoding="utf-8")
    assert 'execCommand("copy")' in clip
    assert "finally {" in clip

    # Round 1 adversarial fixes contracts
    assert "onCloseRef" in annotator and "}, [open, src]);" in annotator
    assert "!isRunning && !isCompacting" in shell_and_stream
    assert 'text-[var(--on-ok' in drawer
    assert 'text-[var(--on-danger' in settings
    assert "safeActiveCell" in office
    html = (ROOT / "agent/ui.html").read_text(encoding="utf-8")
    assert "if (working) return;" in html and "CSS.escape" in html
    themes = (ROOT / "web/src/lib/rudex-themes.ts").read_text(encoding="utf-8")
    assert '"--on-ok"' in themes and '"--on-danger"' in themes and "contrastDark > contrastLight" in themes
