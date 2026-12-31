"""Static architectural and regression contracts for Roadmap v4 Stage 4 (HAR-259):
UI/UX state machines, custom dark theme luminance, 375px mobile responsiveness, and WCAG 2.2 AA.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
SRC_DIR = WEB_DIR / "src"


def test_app_shell_session_switch_compacting_and_drawer_state_machines():
    shell = (SRC_DIR / "components" / "AppShell.tsx").read_text(encoding="utf-8")
    # Session switching clears stale messages immediately and exposes loading/retry states
    assert "loadingSession" in shell
    assert "sessionLoadError" in shell
    assert "void handleOpenSession(sessionLoadError.session)" in shell

    # Session-scoped compaction supporting multiple concurrent sessions
    assert "compactingSids" in shell
    assert "const isCompacting = Boolean(sid && compactingSids.includes(sid));" in shell
    # Forwarding all 3 arguments on onSendNow (text + images + attachments)
    assert "onSendNow={(txt, imgs, atts) => void handleSendNow(txt, imgs, atts)}" in shell
    # Mobile drawer focus trap yields to top-level modals
    assert "drawerOpen && !prefs.zenMode && !settingsOpen && !projectModalOpen && pendingApprovals.length === 0" in shell

    # ArtifactDrawer stays mounted across tab switches to preserve unsaved edits
    assert 'className={tab === "chat" ? "contents" : "hidden"}' in shell
    assert "visible={tab === \"chat\"}" in shell
    assert "escapeDisabled={settingsOpen || projectModalOpen || pendingApprovals.length > 0}" in shell

    # Main content focus indicator & Zen exit safe-area insets
    assert 'id="main-content"' in shell
    assert "focus-visible:outline-2" in shell
    assert "env(safe-area-inset-top)" in shell
    assert "env(safe-area-inset-right)" in shell


def test_fallback_agent_ui_aborts_sse_on_thread_switch():
    html = (ROOT / "agent" / "ui.html").read_text(encoding="utf-8")
    assert "function abortActiveStream()" in html
    assert "let streamSeq = 0;" in html
    assert html.count("abortActiveStream();") >= 2
    assert "mySeq !== streamSeq" in html
    assert "stateEl.textContent = 'stopped';" in html


def test_artifact_drawer_guards_read_errors_races_and_saves():
    drawer = (SRC_DIR / "components" / "ArtifactDrawer.tsx").read_text(encoding="utf-8")
    assert "fileReadSeqRef" in drawer
    assert "fileLoadError" in drawer
    assert "fileLoading" in drawer
    assert "savingFile" in drawer
    assert "if (!open || !visible || escapeDisabled) return;" in drawer
    assert "useFocusTrap(asideRef, open && visible && !escapeDisabled && (isMaximized || isNarrowViewport));" in drawer
    assert "if (!selectedPath || savingFile || fileLoading || fileLoadError) return;" in drawer
    assert "!isBinaryMedia && fileLoadError" in drawer
    assert "!isBinaryMedia && fileLoading" in drawer
    assert "void refreshFiles()" in drawer
    assert "void reloadCurrentFile()" in drawer
    assert 'setSearchQuery("");' in drawer
    assert "focus-visible:ring-2 focus-visible:ring-[var(--accent)]" in drawer
    assert "flex-wrap items-center justify-between gap-1.5" in drawer


def test_chat_view_and_stream_preserve_attachments_and_retry_empty_errors():
    stream = (SRC_DIR / "hooks" / "useChatStream.ts").read_text(encoding="utf-8")
    assert "explicitImages?: string[]" in stream
    assert "explicitAttachments?: ChatAttachment[]" in stream
    assert "prev ? prev.text : queuedFollowUp" in stream

    chat = (SRC_DIR / "components" / "ChatView.tsx").read_text(encoding="utf-8")
    assert "onSendNow(txt, imgs, atts)" in chat
    assert "(msg.text.trim() || msg.error)" in chat
    # Agent Mode popover sits outside .miyori-card to avoid backdrop-filter containing block
    assert "agentPopoverRef" in chat
    assert "absolute bottom-full left-0 right-0 z-40 mb-2" in chat
    assert "sm:left-auto sm:w-80 sm:max-w-[92vw]" in chat


def test_create_studio_state_a11y_and_cutout_padding():
    studio = (SRC_DIR / "components" / "CreateStudioView.tsx").read_text(encoding="utf-8")
    assert "askingAgent" in studio
    assert 'setLastOutput("")' in studio
    assert "object-contain p-2" in studio
    assert "grid-cols-1 gap-2 sm:grid-cols-3" in studio
    assert 'setGalleryFilter("all")' in studio
    # Lightbox uses a native backdrop button, zero clickable <div> elements
    assert "onClick={() => setPreviewItem(null)}" in studio
    assert "onClick={(e) => e.stopPropagation()}" not in studio
    assert 'aria-label={ru ? "Закрыть предпросмотр" : "Close preview"}' in studio


def test_office_preview_a11y_retry_and_responsive_headers():
    office = (SRC_DIR / "components" / "OfficePreview.tsx").read_text(encoding="utf-8")
    assert "viewerRef" in office
    assert "viewerRef.current.getClientRects().length === 0" in office
    assert "aria-label={ru ? `Слайд ${s.index}` : `Slide ${s.index}`}" in office
    assert "retryTick" in office
    assert 'setRetryTick((n) => n + 1)' in office
    assert "${cell} —" in office
    assert office.count("focus-visible:ring-2 focus-visible:ring-[var(--accent)]") >= 2
    assert "flex-wrap items-center justify-between gap-2" in office


def test_custom_dark_theme_luminance_and_system_theme():
    themes = (SRC_DIR / "lib" / "rudex-themes.ts").read_text(encoding="utf-8")
    assert "function normalizeHex(" in themes
    assert "export function hexRelativeLuminance(" in themes
    assert "const surfLum = hexRelativeLuminance(input.customSurface);" in themes
    assert "const bgLum = hexRelativeLuminance(input.customBg);" in themes
    assert "effectiveLum < 0.35" in themes

    layout = (SRC_DIR / "app" / "layout.tsx").read_text(encoding="utf-8")
    assert 'defaultTheme="system"' in layout
    assert "enableSystem={true}" in layout


def test_overlays_and_settings_forms_a11y_contracts():
    hud = (SRC_DIR / "components" / "TelemetryHud.tsx").read_text(encoding="utf-8")
    assert "fixed z-30" in hud
    assert "fixed z-40" not in hud
    assert "overscroll-contain" in hud

    approval = (SRC_DIR / "components" / "ApprovalDialog.tsx").read_text(encoding="utf-8")
    assert "focus-visible:ring-2 focus-visible:ring-[var(--accent)]" in approval

    providers = (SRC_DIR / "components" / "settings" / "ProvidersTab.tsx").read_text(encoding="utf-8")
    assert 'patch.agentMode = "orchestrator"' in providers
    assert 'patch.agentMode = "direct"' in providers
    assert 'autoComplete="off"' in providers
    assert 'type="submit"' in providers

    account = (SRC_DIR / "components" / "settings" / "AccountTab.tsx").read_text(encoding="utf-8")
    assert 'autoComplete="current-password"' in account
    assert 'autoComplete="new-password"' in account
    assert 'autoComplete="username"' in account
    assert "changingPass" in account
    assert "creatingUser" in account
    assert account.count("<form") >= 2

    project_modal = (SRC_DIR / "components" / "ProjectCreateModal.tsx").read_text(encoding="utf-8")
    assert "max-h-[90dvh]" in project_modal

    demeanor = (SRC_DIR / "components" / "settings" / "DemeanorTab.tsx").read_text(encoding="utf-8")
    assert "focus-visible:ring-2 focus-visible:ring-[var(--accent)]" in demeanor
