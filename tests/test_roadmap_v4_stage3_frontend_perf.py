"""Static architectural and regression contracts for Roadmap v4 Stage 3 (HAR-260):
Frontend bundle reduction, RAF streaming batching, waterfall elimination, and SettingsDialog decomposition.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
SRC_DIR = WEB_DIR / "src"


def test_assistant_ui_removed_completely():
    pkg = json.loads((WEB_DIR / "package.json").read_text(encoding="utf-8"))
    assert "@assistant-ui/react" not in pkg.get("dependencies", {})
    assert "@assistant-ui/react" not in pkg.get("devDependencies", {})

    for path in SRC_DIR.rglob("*.ts*"):
        text = path.read_text(encoding="utf-8")
        assert "@assistant-ui/react" not in text, f"Unexpected @assistant-ui/react import in {path}"


def test_next_config_optimizes_icon_and_chart_imports():
    cfg = (WEB_DIR / "next.config.ts").read_text(encoding="utf-8")
    assert "optimizePackageImports" in cfg
    assert '"lucide-react"' in cfg
    assert '"recharts"' in cfg


def test_smooth_stream_preserves_active_raf_across_tokens():
    src = (SRC_DIR / "lib" / "smooth-stream.ts").read_text(encoding="utf-8")
    assert re.search(r"if\s*\(\s*rafRef\.current\s*!==\s*null\s*\)\s*\{?\s*return;", src)
    assert "activeRef" in src
    assert "reducedRef" in src
    # Dedicated unmount cleanup so growing targetText does not cancel and restart RAF every chunk
    assert "}, []);" in src


def test_runtime_store_and_chat_stream_hook_batch_deltas():
    runtime_src = (SRC_DIR / "store" / "runtime.ts").read_text(encoding="utf-8")
    assert "export const useRuntimeStore" in runtime_src
    assert "liveStream" in runtime_src
    assert "telemetrySnapshot" in runtime_src
    assert "telemetryHistory" in runtime_src
    assert "telemetryPaused" in runtime_src
    assert "resetRuntime" in runtime_src

    hook_src = (SRC_DIR / "hooks" / "useChatStream.ts").read_text(encoding="utf-8")
    assert "LIVE_STREAM_THROTTLE_MS = 250" in hook_src
    assert "flushPendingDeltas" in hook_src
    assert "scheduleDeltaFlush" in hook_src
    assert "requestAnimationFrame" in hook_src
    assert "useRuntimeStore" in hook_src
    # Round 1 adversarial fixes: preserve buffered deltas on user cancel, clear liveStream on detach/cancel, use streamSid
    flush_body = hook_src.split("const flushPendingDeltas = () => {", 1)[1].split("const scheduleDeltaFlush", 1)[0]
    assert "ac.signal.aborted" not in flush_body
    assert "if (runIdRef.current !== myRun)" in flush_body
    assert "ev.session_id || streamSid || sid" in hook_src
    assert hook_src.count("patchLiveStream({ active: false })") >= 3


def test_app_shell_avoids_waterfalls_and_render_body_serialization():
    shell = (SRC_DIR / "components" / "AppShell.tsx").read_text(encoding="utf-8")
    assert re.search(r"usePrefsStore\(\s*useShallow\(", shell)
    assert "usePrefsStore.subscribe(" in shell
    assert "JSON.stringify(extractSyncablePrefs(prefs))" not in shell

    # Dynamic splitting for non-initial views/overlays
    assert 'import("./TelemetryHud")' in shell
    assert 'import("./ApprovalDialog")' in shell
    assert 'import("./LoginView")' in shell
    assert "pendingApprovals.length > 0" in shell

    # Lazy tab loading for memories/media + concurrent session open + retry-safe flags + logout reset
    assert "memoriesLoadedRef" in shell
    assert "memoriesInFlightRef" in shell
    assert "mediaLoadedRef" in shell
    assert "mediaInFlightRef" in shell
    assert "resetRuntime()" in shell
    assert "const openRun = detachActiveStream();" in shell
    assert "Promise.all([" in shell
    assert "api.getMessages(" in shell
    assert "api.listApprovals(" in shell


def test_heavy_chat_and_holo_modules_are_dynamically_split():
    md = (SRC_DIR / "components" / "MarkdownView.tsx").read_text(encoding="utf-8")
    assert 'import("./MermaidBlock")' in md
    assert 'import { MermaidBlock } from "./MermaidBlock"' not in md

    chat = (SRC_DIR / "components" / "ChatView.tsx").read_text(encoding="utf-8")
    assert 'import("./McpWidgetRenderer")' in chat
    assert 'import { McpWidgetRenderer' not in chat
    assert "./HoloDynamic" in chat
    assert 'from "./HoloProgressBar"' not in chat
    assert "scrollRafRef" in chat

    # ChatViewProps should stay compact after moving prefs/admin actions into ChatView
    match = re.search(r"interface ChatViewProps \{([\s\S]*?)\n\}", chat)
    assert match is not None, "ChatViewProps interface not found"
    prop_lines = [
        ln.strip()
        for ln in match.group(1).splitlines()
        if ln.strip() and not ln.strip().startswith("//")
    ]
    assert len(prop_lines) <= 30, f"ChatViewProps grew back to {len(prop_lines)} props"

    companion = (SRC_DIR / "components" / "GlobalHoloCompanion.tsx").read_text(encoding="utf-8")
    assert "./HoloDynamic" in companion
    assert 'from "./HoloProgressBar"' not in companion

    login = (SRC_DIR / "components" / "LoginView.tsx").read_text(encoding="utf-8")
    assert "./HoloDynamic" in login
    assert 'from "./HoloProgressBar"' not in login

    # Pure helper modules extracted so main bundle doesn't pull canvas/widget renderers
    holo_lib = (SRC_DIR / "lib" / "holo-progress.ts").read_text(encoding="utf-8")
    assert "export function resolveOrbMode" in holo_lib
    assert "export function computeHoloProgress" in holo_lib

    mcp_lib = (SRC_DIR / "lib" / "mcp-widgets.ts").read_text(encoding="utf-8")
    assert "export function validateMcpWidget" in mcp_lib
    assert "export function extractMcpWidgetsFromText" in mcp_lib


def test_settings_dialog_decomposed_into_lazy_tabs():
    settings_dir = SRC_DIR / "components" / "settings"
    expected_tabs = [
        "GeneralTab.tsx",
        "DemeanorTab.tsx",
        "InferenceTab.tsx",
        "ToolsTab.tsx",
        "ProvidersTab.tsx",
        "VoiceTab.tsx",
        "AppearanceTab.tsx",
        "PresetsTab.tsx",
        "DataTab.tsx",
        "AccountTab.tsx",
    ]
    for fname in expected_tabs:
        assert (settings_dir / fname).is_file(), f"Missing decomposed settings tab: {fname}"

    dialog = (SRC_DIR / "components" / "SettingsDialog.tsx").read_text(encoding="utf-8")
    assert len(dialog.splitlines()) <= 400
    assert dialog.count("useState(") + dialog.count("useState<") <= 5
    # Root dialog must not eagerly fetch tab-specific endpoints on open (real api.get* methods)
    for forbidden in (
        "api.getProviders(",
        "api.getMcpCatalog(",
        "api.getTools(",
        "api.getMcpStatus(",
        "api.getSkills(",
        "api.getPlugins(",
        "api.getUsers(",
        "api.getCtxStats(",
        "api.getPromptsCatalog(",
    ):
        assert forbidden not in dialog, f"SettingsDialog should not eagerly call {forbidden}"

    # Every API-fetching settings tab guards async completions against unmount
    for tab_file in ("ProvidersTab.tsx", "DemeanorTab.tsx", "ToolsTab.tsx", "DataTab.tsx", "AccountTab.tsx"):
        tab_src = (settings_dir / tab_file).read_text(encoding="utf-8")
        assert "mountedRef" in tab_src, f"{tab_file} missing unmount mountedRef guard"
    inference_src = (settings_dir / "InferenceTab.tsx").read_text(encoding="utf-8")
    assert "Выгрузка больших выводов в FTS5 при >" not in inference_src
