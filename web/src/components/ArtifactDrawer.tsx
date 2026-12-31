"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import {
  Archive,
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  Copy,
  Download,
  Eye,
  FileCode2,
  FileSpreadsheet,
  FileText,
  Film,
  Folder,
  FolderArchive,
  Globe,
  Image as ImageIcon,
  Maximize2,
  Minimize2,
  Music,
  PanelLeft,
  RefreshCw,
  Save,
  Search,
  Upload,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { toast } from "sonner";
import { copyText } from "@/lib/clipboard";
import { api } from "@/lib/api";
import { useFocusTrap } from "@/lib/use-focus-trap";
import { usePrefsStore } from "@/store/prefs";
import type { ArtifactItem, ProjectItem, UiLang, WorkspaceFileEntry } from "@/lib/types";
import { MarkdownView } from "./MarkdownView";

const ChartBlock = dynamic(() => import("./ChartBlock").then((m) => m.ChartBlock), { ssr: false });
const MermaidBlock = dynamic(() => import("./MermaidBlock").then((m) => m.MermaidBlock), { ssr: false });
const OfficePreview = dynamic(() => import("./OfficePreview").then((m) => m.OfficePreview), { ssr: false });

interface ArtifactDrawerProps {
  open: boolean;
  visible?: boolean;
  escapeDisabled?: boolean;
  lang: UiLang;
  mode: "files" | "snippet";
  onModeChange: (m: "files" | "snippet") => void;
  artifact: ArtifactItem | null;
  project?: ProjectItem | null;
  refreshSignal?: number;
  targetPath?: string;
  targetPathNonce?: number;
  onClose: () => void;
}

type FileKind = "image" | "video" | "audio" | "pdf" | "office" | "html" | "markdown" | "json" | "code";
type FileFilter = "all" | "media" | "docs" | "code";

function detectFileKind(p: string): FileKind {
  const low = p.trim().toLowerCase();
  if (/\.(png|jpe?g|webp|gif|bmp|avif)$/.test(low)) return "image";
  if (/\.(mp4|webm|mov|m4v|mkv|avi)$/.test(low)) return "video";
  if (/\.(mp3|wav|ogg|m4a)$/.test(low)) return "audio";
  if (/\.pdf$/.test(low)) return "pdf";
  if (/\.(docx?|xlsx?|pptx?|csv|tsv|odt|ods|rtf|zip)$/.test(low)) return "office";
  if (/\.(html?|svg)$/.test(low)) return "html";
  if (/\.md$/.test(low)) return "markdown";
  if (/\.json$/.test(low)) return "json";
  return "code";
}

function formatSize(bytes: number): string {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function FileTypeIcon({ path, kind }: { path: string; kind: FileKind }) {
  const low = path.toLowerCase();
  if (kind === "video") return <Film className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />;
  if (kind === "image") return <ImageIcon className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />;
  if (kind === "audio") return <Music className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />;
  if (/\.(xlsx?|ods|csv|tsv)$/.test(low)) return <FileSpreadsheet className="h-3.5 w-3.5 shrink-0 text-[var(--ok)]" />;
  if (kind === "office" && /\.zip$/.test(low)) return <Archive className="h-3.5 w-3.5 shrink-0 text-[var(--muted)]" />;
  if (kind === "pdf" || kind === "office" || kind === "markdown") {
    return <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--warn)]" />;
  }
  return <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[var(--text-2)]" />;
}

export function ArtifactDrawer({
  open,
  visible = true,
  escapeDisabled = false,
  lang,
  mode,
  onModeChange,
  artifact,
  project,
  refreshSignal = 0,
  targetPath = "",
  targetPathNonce = 0,
  onClose,
}: ArtifactDrawerProps) {
  const ru = lang !== "en";
  const pid = project?.id || "";

  const [files, setFiles] = useState<WorkspaceFileEntry[]>([]);
  const [entryHtml, setEntryHtml] = useState("");
  const [previewToken, setPreviewToken] = useState("");
  const [previewUser, setPreviewUser] = useState("");
  const [wsRoot, setWsRoot] = useState("");
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [uploadingFile, setUploadingFile] = useState(false);
  const [filesError, setFilesError] = useState("");

  const [selectedPath, setSelectedPath] = useState("");
  const [fileContent, setFileContent] = useState("");
  const [fileLoading, setFileLoading] = useState(false);
  const [fileLoadError, setFileLoadError] = useState("");
  const [savingFile, setSavingFile] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [viewTab, setViewTab] = useState<"preview" | "code">("code");
  const [previewNonce, setPreviewNonce] = useState(0);
  const [copied, setCopied] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [filterKind, setFilterKind] = useState<FileFilter>("all");
  const [listOpen, setListOpen] = useState(true);
  const [drawerWidth, setDrawerWidth] = useState(600);
  const [isMaximized, setIsMaximized] = useState(false);
  const [resizing, setResizing] = useState(false);
  const [imageZoom, setImageZoom] = useState<"fit" | number>("fit");
  const uploadRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    try {
      const saved = Number(localStorage.getItem("miyori-drawer-width") || "0");
      if (saved >= 360 && saved <= 1320) setDrawerWidth(saved);
    } catch {
      // ignore storage errors
    }
  }, []);

  const resizeCleanupRef = useRef<(() => void) | null>(null);
  const selectedPathRef = useRef(selectedPath);
  selectedPathRef.current = selectedPath;
  const targetPathRef = useRef(targetPath);
  targetPathRef.current = targetPath;
  const targetNonceRef = useRef(targetPathNonce);
  targetNonceRef.current = targetPathNonce;
  const appliedNonceRef = useRef(-1);

  const refreshSeqRef = useRef(0);
  const fileReadSeqRef = useRef(0);
  const dirtyRef = useRef(false);
  dirtyRef.current = dirty;
  const loadedFileKeyRef = useRef("");
  const [diskUpdateNotice, setDiskUpdateNotice] = useState(false);

  const confirmDiscardIfDirty = useCallback((): boolean => {
    if (!dirtyRef.current) return true;
    if (typeof window === "undefined") return true;
    return window.confirm(
      ru
        ? "Есть несохранённые правки файла. Отбросить изменения?"
        : "You have unsaved file edits. Discard changes?",
    );
  }, [ru]);

  useEffect(() => {
    if (!open || !visible || escapeDisabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.key !== "Escape") return;
      if (isMaximized) setIsMaximized(false);
      else if (confirmDiscardIfDirty()) {
        setDirty(false);
        setDiskUpdateNotice(false);
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, visible, escapeDisabled, isMaximized, onClose, confirmDiscardIfDirty]);

  useEffect(() => {
    return () => {
      resizeCleanupRef.current?.();
    };
  }, []);

  useEffect(() => {
    setImageZoom("fit");
  }, [selectedPath]);

  const zenMode = usePrefsStore((s) => s.zenMode);
  const asideRef = useRef<HTMLElement>(null);
  const [isNarrowViewport, setIsNarrowViewport] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const syncNarrow = () => setIsNarrowViewport(window.innerWidth < 1024);
    syncNarrow();
    window.addEventListener("resize", syncNarrow);
    return () => window.removeEventListener("resize", syncNarrow);
  }, []);

  useFocusTrap(asideRef, open && visible && !escapeDisabled && (isMaximized || isNarrowViewport));

  const getMaxDrawerWidth = useCallback(() => {
    if (typeof window === "undefined") return 960;
    const sidebarW = !zenMode && window.innerWidth >= 1024 ? 272 : 0;
    return Math.min(1320, Math.max(360, window.innerWidth - sidebarW - 180));
  }, [zenMode]);

  const applyDrawerWidth = useCallback(
    (nextRaw: number) => {
      const clamped = Math.max(360, Math.min(getMaxDrawerWidth(), Math.round(nextRaw)));
      setDrawerWidth(clamped);
      try {
        localStorage.setItem("miyori-drawer-width", String(clamped));
      } catch {
        // ignore storage errors
      }
    },
    [getMaxDrawerWidth],
  );

  const cycleDrawerPreset = useCallback(() => {
    const presets = [480, 640, 860];
    const next = presets.find((p) => p > drawerWidth + 24) ?? presets[0];
    applyDrawerWidth(next);
  }, [drawerWidth, applyDrawerWidth]);

  const startResize = useCallback((e: React.PointerEvent) => {
    e.preventDefault();
    resizeCleanupRef.current?.();
    setResizing(true);
    let latestWidth = drawerWidth;
    const onMove = (ev: PointerEvent) => {
      const maxW = getMaxDrawerWidth();
      const next = Math.max(360, Math.min(maxW, Math.round(window.innerWidth - ev.clientX)));
      latestWidth = next;
      setDrawerWidth(next);
    };
    const cleanup = () => {
      setResizing(false);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", cleanup);
      window.removeEventListener("pointercancel", cleanup);
      window.removeEventListener("blur", cleanup);
      resizeCleanupRef.current = null;
      try {
        localStorage.setItem("miyori-drawer-width", String(latestWidth));
      } catch {
        // ignore storage errors
      }
    };
    resizeCleanupRef.current = cleanup;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", cleanup);
    window.addEventListener("pointercancel", cleanup);
    window.addEventListener("blur", cleanup);
  }, [drawerWidth, getMaxDrawerWidth]);

  useEffect(() => {
    fileReadSeqRef.current += 1;
    setSelectedPath("");
    setFileContent("");
    setFileLoading(false);
    setFileLoadError("");
    setDirty(false);
    setFilesError("");
    setDiskUpdateNotice(false);
    loadedFileKeyRef.current = "";
  }, [pid]);

  useEffect(() => {
    if (!open || mode !== "files" || !targetPath || appliedNonceRef.current === targetPathNonce) return;
    appliedNonceRef.current = targetPathNonce;
    if (targetPath !== selectedPathRef.current && !confirmDiscardIfDirty()) return;
    setDirty(false);
    setDiskUpdateNotice(false);
    setSelectedPath(targetPath);
    setViewTab(detectFileKind(targetPath) !== "code" ? "preview" : "code");
    if (typeof window !== "undefined" && window.innerWidth < 780) {
      setListOpen(false);
    }
  }, [open, mode, targetPath, targetPathNonce, confirmDiscardIfDirty]);

  const refreshFiles = useCallback(async () => {
    const seq = ++refreshSeqRef.current;
    setLoadingFiles(true);
    setFilesError("");
    try {
      const res = await api.listProjectFiles(pid || undefined);
      if (seq !== refreshSeqRef.current) return;
      const nextFiles = res.files || [];
      setFiles(nextFiles);
      setEntryHtml(res.entry_html || "");
      setPreviewToken(res.preview_token || "");
      setPreviewUser(res.preview_user || "");
      setWsRoot(res.root || "");
      const pendingTarget =
        targetPathRef.current && appliedNonceRef.current !== targetNonceRef.current
          ? targetPathRef.current
          : "";
      const curSelected = selectedPathRef.current;
      const curStillExists = curSelected && nextFiles.some((f) => f.path === curSelected);
      if (pendingTarget) {
        appliedNonceRef.current = targetNonceRef.current;
        if (pendingTarget === curSelected || confirmDiscardIfDirty()) {
          setDirty(false);
          setDiskUpdateNotice(false);
          setSelectedPath(pendingTarget);
          setViewTab(detectFileKind(pendingTarget) !== "code" ? "preview" : "code");
        }
      } else if (curStillExists) {
        // Keep user's selected file stable across background refreshes.
      } else if (res.entry_html) {
        setSelectedPath(res.entry_html);
        setViewTab("preview");
      } else if (nextFiles.length) {
        const first = nextFiles[0].path;
        setSelectedPath(first);
        setViewTab(detectFileKind(first) !== "code" ? "preview" : "code");
      }
    } catch (err) {
      if (seq !== refreshSeqRef.current) return;
      setFiles([]);
      setFilesError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === refreshSeqRef.current) {
        setLoadingFiles(false);
      }
    }
  }, [pid]);

  useEffect(() => {
    if (!open || mode !== "files") return;
    void refreshFiles();
  }, [open, mode, refreshSignal, refreshFiles]);

  const selectedKind = detectFileKind(selectedPath);
  const isBinaryMedia =
    selectedKind === "image" ||
    selectedKind === "video" ||
    selectedKind === "audio" ||
    selectedKind === "pdf" ||
    selectedKind === "office";

  const reloadCurrentFile = useCallback(async () => {
    const reqPath = selectedPath;
    const reqPid = pid;
    if (!reqPath || isBinaryMedia) return;
    const readSeq = ++fileReadSeqRef.current;
    setDirty(false);
    setDiskUpdateNotice(false);
    setFileLoading(true);
    setFileLoadError("");
    try {
      const res = await api.readProjectFile(reqPath, reqPid || undefined);
      if (readSeq !== fileReadSeqRef.current || selectedPathRef.current !== reqPath) return;
      setFileContent(res.content || "");
      setDirty(false);
      setDiskUpdateNotice(false);
      setFileLoadError("");
      loadedFileKeyRef.current = `${reqPid}:${reqPath}`;
    } catch (err) {
      if (readSeq !== fileReadSeqRef.current || selectedPathRef.current !== reqPath) return;
      const msg = err instanceof Error ? err.message : ru ? "Не удалось перечитать файл" : "Failed to reload file";
      setFileLoadError(msg);
      toast.error(msg);
    } finally {
      if (readSeq === fileReadSeqRef.current) {
        setFileLoading(false);
      }
    }
  }, [selectedPath, isBinaryMedia, pid, ru]);

  useEffect(() => {
    if (!open || mode !== "files" || !selectedPath || isBinaryMedia) {
      if (isBinaryMedia) {
        setFileContent("");
        setFileLoading(false);
        setFileLoadError("");
        setDirty(false);
        setDiskUpdateNotice(false);
      }
      return;
    }
    const fileKey = `${pid}:${selectedPath}`;
    if (dirtyRef.current && loadedFileKeyRef.current === fileKey) {
      setDiskUpdateNotice(true);
      return;
    }
    const readSeq = ++fileReadSeqRef.current;
    if (loadedFileKeyRef.current !== fileKey) {
      setFileContent("");
    }
    setFileLoading(true);
    setFileLoadError("");
    let cancelled = false;
    api
      .readProjectFile(selectedPath, pid || undefined)
      .then((res) => {
        if (cancelled || readSeq !== fileReadSeqRef.current) return;
        setFileContent(res.content || "");
        setDirty(false);
        setDiskUpdateNotice(false);
        setFileLoadError("");
        setFileLoading(false);
        loadedFileKeyRef.current = fileKey;
      })
      .catch((err) => {
        if (cancelled || readSeq !== fileReadSeqRef.current) return;
        setFileLoading(false);
        setFileLoadError(
          err instanceof Error ? err.message : ru ? "Не удалось загрузить файл" : "Failed to load file",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [open, mode, selectedPath, isBinaryMedia, pid, refreshSignal, ru]);

  const counts = useMemo(() => {
    let media = 0;
    let docs = 0;
    let code = 0;
    for (const f of files) {
      const k = detectFileKind(f.path);
      if (k === "image" || k === "video" || k === "audio") media += 1;
      else if (k === "pdf" || k === "office" || k === "markdown") docs += 1;
      else code += 1;
    }
    return { all: files.length, media, docs, code };
  }, [files]);

  const groupedFiles = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = files.filter((f) => {
      if (q && !f.path.toLowerCase().includes(q)) return false;
      if (filterKind === "all") return true;
      const k = detectFileKind(f.path);
      if (filterKind === "media") return k === "image" || k === "video" || k === "audio";
      if (filterKind === "docs") return k === "pdf" || k === "office" || k === "markdown";
      return k === "code" || k === "html";
    });
    const groups = new Map<string, WorkspaceFileEntry[]>();
    for (const f of filtered) {
      const parts = f.path.split("/");
      const folder = parts.length > 1 ? parts.slice(0, -1).join("/") : "";
      if (!groups.has(folder)) groups.set(folder, []);
      groups.get(folder)!.push(f);
    }
    return Array.from(groups.entries()).sort(([a], [b]) => {
      if (a === b) return 0;
      if (!a) return 1;
      if (!b) return -1;
      return a.localeCompare(b);
    });
  }, [files, searchQuery, filterKind]);

  if (!open) return null;

  const isHtmlOrSvgSnippet = Boolean(artifact && /^(html|htm|svg|xml)$/i.test(artifact.language.trim()));
  const isChartSnippet = Boolean(artifact && /^(chart|json:chart)$/i.test(artifact.language.trim()));
  const isMermaidSnippet = Boolean(artifact && /^mermaid$/i.test(artifact.language.trim()));

  const buildPreviewUrl = (target: string) => {
    if (!previewToken || !target) return "";
    const encodedTarget = target.split("/").map(encodeURIComponent).join("/");
    if (pid) {
      return `/agent/api/projects/${encodeURIComponent(pid)}/preview/${encodeURIComponent(previewToken)}/${encodedTarget}`;
    }
    if (previewUser) {
      return `/agent/api/workspace/preview/${encodeURIComponent(previewUser)}/${encodeURIComponent(previewToken)}/${encodedTarget}`;
    }
    return "";
  };

  const selectedPreviewUrl = selectedPath ? buildPreviewUrl(selectedPath) : "";
  const previewUrl = (() => {
    if (selectedKind === "html" || (isBinaryMedia && selectedKind !== "office")) return selectedPreviewUrl;
    if (entryHtml) return buildPreviewUrl(entryHtml);
    return "";
  })();
  const canPreview = Boolean(previewUrl || selectedKind === "markdown" || selectedKind === "office" || selectedKind === "json");
  const displayBrowserPath = selectedPath || entryHtml || "";
  const fullBrowserUrl =
    typeof window !== "undefined" && previewUrl ? `${window.location.origin}${previewUrl}` : previewUrl;

  const zipUrl = pid ? `/agent/api/projects/${encodeURIComponent(pid)}/archive.zip` : "/agent/api/workspace/archive.zip";

  const downloadFileUrl = (p: string) =>
    pid
      ? `/agent/api/projects/${encodeURIComponent(pid)}/file?path=${encodeURIComponent(p)}&download=1`
      : `/agent/api/workspace/file?path=${encodeURIComponent(p)}&download=1`;

  const selectedEntry = files.find((f) => f.path === selectedPath);

  const handleUploadFromDrawer = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    setUploadingFile(true);
    let lastRelPath = "";
    try {
      for (const f of Array.from(fileList).slice(0, 6)) {
        const res = await api.uploadWorkspaceFile(f, pid || undefined);
        lastRelPath = res.rel_path;
      }
      toast.success(ru ? "Файлы загружены в рабочую папку" : "Uploaded to workspace");
      await refreshFiles();
      if (lastRelPath && (lastRelPath === selectedPathRef.current || confirmDiscardIfDirty())) {
        setDirty(false);
        setDiskUpdateNotice(false);
        setSelectedPath(lastRelPath);
        setViewTab(detectFileKind(lastRelPath) !== "code" ? "preview" : "code");
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setUploadingFile(false);
    }
  };

  const handleSaveEditedFile = async () => {
    if (!selectedPath || savingFile || fileLoading || fileLoadError) return;
    setSavingFile(true);
    try {
      await api.saveProjectFile(selectedPath, fileContent, pid || undefined);
      setDirty(false);
      setDiskUpdateNotice(false);
      toast.success(ru ? `Сохранено: ${selectedPath}` : `Saved: ${selectedPath}`);
      await refreshFiles();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingFile(false);
    }
  };

  const handleDownloadSnippet = () => {
    if (!artifact) return;
    const ext =
      artifact.language === "python"
        ? "py"
        : artifact.language === "javascript"
          ? "js"
          : artifact.language === "typescript"
            ? "ts"
            : artifact.language || "txt";
    const fname = artifact.title.includes(".") ? artifact.title : `${artifact.title}.${ext}`;
    const blob = new Blob([artifact.content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fname;
    a.click();
    URL.revokeObjectURL(url);
  };

  const splitMode = isMaximized || drawerWidth >= 780;

  return (
    <>
      {resizing && <div className="fixed inset-0 z-50 cursor-col-resize select-none" />}
      <aside
        ref={asideRef}
        role={isMaximized || isNarrowViewport ? "dialog" : "complementary"}
        aria-modal={isMaximized || isNarrowViewport ? true : undefined}
        aria-label={ru ? "Панель файлов и холста" : "Project files and canvas drawer"}
        style={!isMaximized ? ({ "--drawer-w": `${drawerWidth}px` } as React.CSSProperties) : undefined}
        className={
          isMaximized
            ? "fixed inset-0 z-50 flex flex-col bg-[var(--surface)] shadow-2xl"
            : "fixed inset-0 z-40 flex flex-col border-l border-[var(--border)] bg-[var(--surface)] shadow-2xl lg:relative lg:inset-auto lg:z-auto lg:w-[var(--drawer-w)] lg:shrink-0"
        }
      >
        {!isMaximized && (
          <div
            role="separator"
            tabIndex={0}
            aria-orientation="vertical"
            aria-valuemin={360}
            aria-valuemax={1320}
            aria-valuenow={drawerWidth}
            aria-label={ru ? "Изменить ширину панели (стрелки влево/вправо)" : "Resize panel (Left/Right arrow keys)"}
            title={ru ? "Потяните или используйте клавиши курсора (двойной клик — сброс)" : "Drag or use arrow keys to resize (double-click to reset)"}
            onPointerDown={startResize}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft") {
                e.preventDefault();
                applyDrawerWidth(drawerWidth + (e.shiftKey ? 100 : 40));
              } else if (e.key === "ArrowRight") {
                e.preventDefault();
                applyDrawerWidth(drawerWidth - (e.shiftKey ? 100 : 40));
              } else if (e.key === "Home") {
                e.preventDefault();
                applyDrawerWidth(360);
              } else if (e.key === "End") {
                e.preventDefault();
                applyDrawerWidth(getMaxDrawerWidth());
              } else if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                cycleDrawerPreset();
              }
            }}
            onDoubleClick={() => applyDrawerWidth(600)}
            className="hidden lg:flex absolute left-0 top-0 bottom-0 w-2 -ml-1 cursor-col-resize z-30 items-center justify-center group"
          >
            <span className="h-12 w-0.5 rounded-full bg-transparent transition-colors group-hover:bg-[var(--accent)] group-focus-visible:bg-[var(--accent)]" />
          </div>
        )}
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[var(--border)] px-3.5 pb-2.5 pt-[max(10px,env(safe-area-inset-top))]">
          <div className="flex items-center gap-1 rounded-xl bg-[var(--surface-2)] p-1 text-xs">
            <button
              type="button"
              onClick={() => onModeChange("files")}
              className={`flex cursor-pointer items-center gap-1.5 rounded-lg px-2.5 py-1 font-medium ${
                mode === "files" ? "bg-[var(--surface)] text-[var(--accent)] shadow-xs" : "text-[var(--muted)]"
              }`}
            >
              <FolderArchive className="h-3.5 w-3.5" />
              <span>{ru ? "Файлы проекта" : "Project Files"}</span>
              {files.length > 0 && <span className="font-mono text-[11px]">({files.length})</span>}
            </button>
            <button
              type="button"
              onClick={() => {
                if (mode !== "snippet" && !confirmDiscardIfDirty()) return;
                setDirty(false);
                setDiskUpdateNotice(false);
                onModeChange("snippet");
              }}
              className={`flex cursor-pointer items-center gap-1.5 rounded-lg px-2.5 py-1 font-medium ${
                mode === "snippet" ? "bg-[var(--surface)] text-[var(--accent)] shadow-xs" : "text-[var(--muted)]"
              }`}
            >
              <Code2 className="h-3.5 w-3.5" />
              <span>{ru ? "Холст" : "Canvas"}</span>
            </button>
          </div>

          <div className="flex items-center gap-1">
            {!isMaximized && (
              <button
                type="button"
                onClick={cycleDrawerPreset}
                aria-label={ru ? "Переключить ширину панели" : "Cycle panel width"}
                title={ru ? "Переключить ширину панели (480 / 640 / 860 px)" : "Cycle panel width (480 / 640 / 860 px)"}
                className="hidden lg:inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 font-mono text-[11px] text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
              >
                <span>{drawerWidth}px</span>
              </button>
            )}
            {mode === "files" && files.length > 0 && (
              <button
                type="button"
                onClick={() => setListOpen((v) => !v)}
                aria-label={listOpen ? (ru ? "Скрыть дерево файлов" : "Hide file tree") : (ru ? "Показать дерево файлов" : "Show file tree")}
                title={listOpen ? (ru ? "Скрыть дерево файлов" : "Hide file tree") : (ru ? "Показать дерево файлов" : "Show file tree")}
                className={`inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-lg p-1.5 transition-colors ${
                  listOpen ? "text-[var(--accent)] bg-[var(--accent-soft)]" : "text-[var(--muted)] hover:text-[var(--text)]"
                }`}
              >
                <PanelLeft className="h-4 w-4" />
              </button>
            )}
            <button
              type="button"
              onClick={() => setIsMaximized((v) => !v)}
              aria-label={isMaximized ? (ru ? "Свернуть панель" : "Restore drawer") : (ru ? "Развернуть на весь экран" : "Maximize drawer")}
              title={isMaximized ? (ru ? "Свернуть (Esc)" : "Restore (Esc)") : (ru ? "На весь экран" : "Maximize")}
              className="hidden sm:inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-lg p-1.5 text-[var(--muted)] hover:text-[var(--text)]"
            >
              {isMaximized ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
            </button>
            <button
              type="button"
              onClick={() => {
                if (!confirmDiscardIfDirty()) return;
                setDirty(false);
                setDiskUpdateNotice(false);
                setIsMaximized(false);
                onClose();
              }}
              aria-label={ru ? "Закрыть панель файлов" : "Close drawer"}
              className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-lg p-1.5 text-[var(--muted)] hover:text-[var(--text)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

      {mode === "files" ? (
        <div className="flex min-h-0 flex-1 flex-col">
          {/* Project path + Upload + Refresh + ZIP */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--surface-2)] px-3.5 py-2 text-xs">
            <div className="min-w-0 flex-1">
              <div className="font-medium text-[var(--text)]">
                {project ? project.name : ru ? "Рабочая папка сервера" : "Server Workspace"}
              </div>
              {wsRoot && (
                <div className="truncate font-mono text-[11px] text-[var(--muted)]" title={wsRoot}>
                  {wsRoot}
                </div>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              <input
                ref={uploadRef}
                type="file"
                multiple
                className="hidden"
                onChange={(e) => {
                  void handleUploadFromDrawer(e.target.files);
                  e.currentTarget.value = "";
                }}
              />
              <button
                type="button"
                disabled={uploadingFile}
                onClick={() => uploadRef.current?.click()}
                title={ru ? "Загрузить файл в рабочую папку" : "Upload file to workspace"}
                className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1.5 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)] disabled:opacity-50"
              >
                <Upload className={`h-3.5 w-3.5 ${uploadingFile ? "animate-pulse" : ""}`} />
                <span className="hidden sm:inline">{ru ? "Загрузить" : "Upload"}</span>
              </button>
              <button
                type="button"
                onClick={() => void refreshFiles()}
                aria-label={ru ? "Обновить список файлов" : "Refresh files"}
                title={ru ? "Обновить список файлов" : "Refresh files"}
                className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] bg-[var(--surface)] p-1.5 text-[var(--text-2)] hover:border-[var(--accent)]"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loadingFiles ? "animate-spin" : ""}`} />
              </button>
              <a
                href={zipUrl}
                download
                className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent)] px-2.5 py-1.5 text-xs font-medium text-[var(--on-accent)] hover:bg-[var(--accent-hover)]"
              >
                <Archive className="h-3.5 w-3.5" />
                <span>.zip</span>
              </a>
            </div>
          </div>

          {filesError ? (
            <div className="m-4 space-y-2 rounded-xl border border-[var(--danger)]/40 bg-[var(--accent-soft)] p-4 text-xs text-[var(--danger)]">
              <div className="font-semibold">{ru ? "Не удалось загрузить файлы проекта" : "Failed to load project files"}</div>
              <div className="font-mono break-all">{filesError}</div>
              <button
                type="button"
                onClick={() => void refreshFiles()}
                className="inline-flex min-h-6 cursor-pointer items-center gap-1 rounded-lg border border-[var(--danger)]/40 bg-[var(--surface)] px-2.5 py-1 text-xs font-medium text-[var(--text)] hover:border-[var(--accent)]"
              >
                <RefreshCw className="h-3 w-3" />
                <span>{ru ? "Повторить" : "Retry"}</span>
              </button>
            </div>
          ) : files.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center p-6 text-center text-sm text-[var(--muted)]">
              <FileCode2 className="mb-2 h-8 w-8 opacity-50" />
              <p>{ru ? "В рабочей папке проекта пока нет файлов." : "No project files yet in this workspace."}</p>
              <p className="mt-1 text-xs">
                {ru
                  ? "Загрузите видео/документ кнопкой сверху или попросите агента собрать проект."
                  : "Upload files above or ask the agent to generate files."}
              </p>
            </div>
          ) : (
            <div className={splitMode ? "flex min-h-0 flex-1 flex-row" : "flex min-h-0 flex-1 flex-col"}>
              {/* Adaptive Explorer: left sidebar when wide/maximized, collapsible top bar when narrow */}
              {(!splitMode || listOpen) && (
                <div
                  className={
                    splitMode
                      ? "flex w-72 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--surface-2)]/40 min-h-0"
                      : "border-b border-[var(--border)] bg-[var(--surface-2)]/40"
                  }
                >
                  {!splitMode && (
                    <div className="flex items-center justify-between gap-2 px-3 py-1.5 text-xs">
                      <button
                        type="button"
                        onClick={() => setListOpen((v) => !v)}
                        className="inline-flex cursor-pointer items-center gap-1.5 font-medium text-[var(--text-2)] hover:text-[var(--text)]"
                      >
                        {listOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                        <span>{listOpen ? (ru ? "Список файлов" : "File explorer") : selectedPath || (ru ? "Показать файлы" : "Show files")}</span>
                        <span className="font-mono text-[11px] text-[var(--muted)]">({files.length})</span>
                      </button>
                      {selectedPath && (
                        <button
                          type="button"
                          onClick={() => setListOpen((v) => !v)}
                          className="cursor-pointer rounded-md px-2 py-0.5 text-[11px] text-[var(--accent)] hover:bg-[var(--accent-soft)]"
                        >
                          {listOpen ? (ru ? "Развернуть превью" : "Expand preview") : ru ? "Выбрать другой файл" : "Switch file"}
                        </button>
                      )}
                    </div>
                  )}

                  {listOpen && (
                    <div className={splitMode ? "flex min-h-0 flex-1 flex-col gap-2 px-3 py-2" : "space-y-2 border-t border-[var(--border)]/70 px-3 py-2"}>
                    {/* Search & Category Filter */}
                    <div className="flex flex-wrap items-center gap-1.5">
                      <div className="relative min-w-[140px] flex-1">
                        <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--muted)]" />
                        <input
                          aria-label={ru ? "Поиск по файлам" : "Search files"}
                          type="text"
                          value={searchQuery}
                          onChange={(e) => setSearchQuery(e.target.value)}
                          placeholder={ru ? "Поиск по файлам…" : "Search files…"}
                          className="h-7 w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] pl-7 pr-2 text-xs text-[var(--text)] placeholder:text-[var(--muted)] focus:border-[var(--accent)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                        />
                      </div>
                      <div className="flex items-center gap-1 text-[11px]">
                        {(
                          [
                            ["all", ru ? "Все" : "All", counts.all],
                            ["media", ru ? "Медиа" : "Media", counts.media],
                            ["docs", ru ? "Доки" : "Docs", counts.docs],
                            ["code", ru ? "Код" : "Code", counts.code],
                          ] as const
                        ).map(([id, label, cnt]) => (
                          <button
                            key={id}
                            type="button"
                            onClick={() => setFilterKind(id)}
                            className={`cursor-pointer rounded-lg px-2 py-1 font-medium transition-colors ${
                              filterKind === id
                                ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                                : "text-[var(--muted)] hover:bg-[var(--surface)] hover:text-[var(--text)]"
                            }`}
                          >
                            {label} {cnt > 0 ? cnt : ""}
                          </button>
                        ))}
                      </div>
                    </div>

                    {/* Grouped Vertical File List */}
                    <div className={splitMode ? "min-h-0 flex-1 space-y-2 overflow-y-auto overscroll-contain pr-1" : "max-h-52 space-y-2 overflow-y-auto overscroll-contain pr-1"}>
                      {groupedFiles.length === 0 ? (
                        <div className="flex flex-col items-center gap-2 py-3 text-center text-xs text-[var(--muted)]">
                          <span>{ru ? "Файлы по фильтру не найдены" : "No matching files"}</span>
                          {(searchQuery || filterKind !== "all") && (
                            <button
                              type="button"
                              onClick={() => {
                                setSearchQuery("");
                                setFilterKind("all");
                              }}
                              className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--text)] hover:border-[var(--accent)]"
                            >
                              {ru ? "Сбросить фильтр" : "Reset filter"}
                            </button>
                          )}
                        </div>
                      ) : (
                        groupedFiles.map(([folder, items]) => (
                          <div key={folder || "__root"} className="space-y-0.5">
                            <div className="flex items-center gap-1.5 px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--muted)]">
                              <Folder className="h-3 w-3" />
                              <span>{folder || (ru ? "Корень" : "Root")}</span>
                            </div>
                            {items.map((f) => {
                              const k = detectFileKind(f.path);
                              const active = selectedPath === f.path;
                              const baseName = f.path.split("/").pop() || f.path;
                              return (
                                <div
                                  key={f.path}
                                  className={`group flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-xs transition-colors ${
                                    active
                                      ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                                      : "text-[var(--text-2)] hover:bg-[var(--surface)] hover:text-[var(--text)]"
                                  }`}
                                >
                                  <button
                                    type="button"
                                    onClick={() => {
                                      if (f.path !== selectedPath && !confirmDiscardIfDirty()) return;
                                      setDirty(false);
                                      setDiskUpdateNotice(false);
                                      setSelectedPath(f.path);
                                      setViewTab(k !== "code" ? "preview" : "code");
                                    }}
                                    className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left"
                                    title={f.path}
                                  >
                                    <FileTypeIcon path={f.path} kind={k} />
                                    <span className="truncate font-mono text-[12px]">{baseName}</span>
                                  </button>
                                  <div className="flex shrink-0 items-center gap-1.5">
                                    <span className="font-mono text-[10px] text-[var(--muted)]">
                                      {formatSize(f.size)}
                                    </span>
                                    <a
                                      href={downloadFileUrl(f.path)}
                                      download
                                      aria-label={ru ? `Скачать ${baseName}` : `Download ${baseName}`}
                                      title={ru ? "Скачать" : "Download"}
                                      className="inline-flex min-h-6 min-w-6 items-center justify-center rounded p-0.5 text-[var(--muted)] opacity-75 hover:text-[var(--accent)] group-hover:opacity-100"
                                    >
                                      <Download className="h-3 w-3" />
                                    </a>
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                )}
              </div>
              )}

              {/* Preview & Source Column */}
              <div className="flex min-w-0 min-h-0 flex-1 flex-col">
              {/* View mode switch + Download/Save */}
              <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-[var(--border)] px-3 py-1.5 text-xs">
                <div className="flex flex-wrap items-center gap-1">
                  {canPreview && (
                    <button
                      type="button"
                      onClick={() => {
                        if (dirty && selectedKind === "html") {
                          toast.info(
                            ru
                              ? "Предпросмотр показывает сохранённую версию с диска. Сохраните файл, чтобы увидеть правки."
                              : "Preview shows the saved disk version. Save the file to preview edits.",
                          );
                        }
                        setViewTab("preview");
                      }}
                      className={`inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 font-medium ${
                        viewTab === "preview" ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--muted)]"
                      }`}
                    >
                      <Eye className="h-3.5 w-3.5" />
                      <span>{ru ? "Предпросмотр" : "Preview"}</span>
                    </button>
                  )}
                  {!isBinaryMedia && (
                    <button
                      type="button"
                      onClick={() => setViewTab("code")}
                      className={`inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 font-medium ${
                        viewTab === "code" || !canPreview ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--muted)]"
                      }`}
                    >
                      <Code2 className="h-3.5 w-3.5" />
                      <span>{ru ? "Код файла" : "Source"}</span>
                    </button>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {diskUpdateNotice && dirty && !isBinaryMedia && (
                    <button
                      type="button"
                      onClick={() => {
                        if (confirmDiscardIfDirty()) void reloadCurrentFile();
                      }}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--warn)]/50 bg-[var(--warn)]/10 px-2 py-1 text-[11px] font-medium text-[var(--warn)]"
                    >
                      <span>{ru ? "Обновлён на диске · Перечитать" : "Updated on disk · Reload"}</span>
                    </button>
                  )}
                  {dirty && !isBinaryMedia && !fileLoadError && !fileLoading && (
                    <button
                      type="button"
                      disabled={savingFile}
                      onClick={handleSaveEditedFile}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[var(--ok)] px-2 py-1 font-medium text-[var(--on-ok,#111318)] disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <Save className="h-3.5 w-3.5" />
                      <span>{savingFile ? (ru ? "Сохранение…" : "Saving…") : ru ? "Сохранить" : "Save"}</span>
                    </button>
                  )}
                  {previewUrl && (
                    <a
                      href={previewUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      aria-label={ru ? "Открыть в новой вкладке браузера" : "Open in browser tab"}
                      title={ru ? "Открыть в новой вкладке браузера" : "Open in browser tab"}
                      className="inline-flex min-h-6 min-w-6 items-center justify-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1 text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
                    >
                      <Globe className="h-3.5 w-3.5" />
                    </a>
                  )}
                  {selectedPath && (
                    <a
                      href={downloadFileUrl(selectedPath)}
                      download
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1 text-[var(--text-2)] hover:border-[var(--accent)]"
                    >
                      <Download className="h-3.5 w-3.5" />
                      <span className="max-w-[110px] truncate sm:max-w-[140px]">{selectedPath.split("/").pop()}</span>
                    </a>
                  )}
                </div>
              </div>

              {/* Mini browser address bar when previewing a URL */}
              {viewTab === "preview" && previewUrl && (
                <div className="flex items-center gap-1.5 border-b border-[var(--border)] bg-[var(--surface-2)]/75 px-3 py-1.5 text-[11px]">
                  <Globe className="h-3.5 w-3.5 shrink-0 text-[var(--muted)]" />
                  <div
                    className="min-w-0 flex-1 truncate rounded-md border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 font-mono text-[11px] text-[var(--text-2)]"
                    title={fullBrowserUrl}
                  >
                    {displayBrowserPath}
                  </div>
                  <button
                    type="button"
                    onClick={() => setPreviewNonce((n) => n + 1)}
                    aria-label={ru ? "Перезагрузить превью" : "Reload preview"}
                    title={ru ? "Перезагрузить превью" : "Reload preview"}
                    className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-md p-1 text-[var(--muted)] hover:bg-[var(--surface)] hover:text-[var(--text)]"
                  >
                    <RefreshCw className="h-3 w-3" />
                  </button>
                  <a
                    href={previewUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    title={ru ? "Открыть в браузере" : "Open in browser"}
                    className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[11px] text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
                  >
                    <Globe className="h-3 w-3" />
                    <span>{ru ? "Браузер" : "Open"}</span>
                  </a>
                </div>
              )}

              {/* Content area */}
              <div className="min-h-0 flex-1 overflow-hidden">
                {viewTab === "preview" && selectedKind === "image" && previewUrl ? (
                  <div className="flex h-full w-full flex-col bg-black/15">
                    <div className="flex items-center justify-end gap-1 border-b border-[var(--border)] bg-[var(--surface-2)]/70 px-3 py-1 text-[11px]">
                      <button
                        type="button"
                        onClick={() => setImageZoom("fit")}
                        className={`cursor-pointer rounded px-2 py-0.5 ${imageZoom === "fit" ? "bg-[var(--accent-soft)] text-[var(--accent)] font-medium" : "text-[var(--muted)] hover:text-[var(--text)]"}`}
                      >
                        {ru ? "По экрану" : "Fit"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setImageZoom((z) => Math.max(25, (z === "fit" ? 100 : z) - 25))}
                        aria-label={ru ? "Уменьшить" : "Zoom out"}
                        className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--text)]"
                        title={ru ? "Уменьшить" : "Zoom out"}
                      >
                        <ZoomOut className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setImageZoom(100)}
                        className={`cursor-pointer rounded px-2 py-0.5 font-mono ${imageZoom === 100 ? "bg-[var(--accent-soft)] text-[var(--accent)] font-medium" : "text-[var(--muted)] hover:text-[var(--text)]"}`}
                      >
                        {imageZoom === "fit" ? "100%" : `${imageZoom}%`}
                      </button>
                      <button
                        type="button"
                        onClick={() => setImageZoom((z) => Math.min(400, (z === "fit" ? 100 : z) + 25))}
                        aria-label={ru ? "Увеличить" : "Zoom in"}
                        className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--text)]"
                        title={ru ? "Увеличить" : "Zoom in"}
                      >
                        <ZoomIn className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <div className="flex flex-1 min-h-0 items-center justify-center overflow-auto p-4">
                      <img
                        key={`${previewUrl}-${previewNonce}`}
                        src={previewUrl}
                        alt={selectedPath}
                        style={
                          imageZoom === "fit"
                            ? undefined
                            : { width: `${imageZoom}%`, maxWidth: "none", maxHeight: "none" }
                        }
                        className={
                          imageZoom === "fit"
                            ? "max-h-full max-w-full rounded-xl border border-[var(--border)] object-contain shadow-sm"
                            : "rounded-xl border border-[var(--border)] shadow-sm"
                        }
                      />
                    </div>
                  </div>
                ) : viewTab === "preview" && selectedKind === "video" && previewUrl ? (
                  <div className="flex h-full w-full items-center justify-center bg-black p-3">
                    <video
                      key={`${previewUrl}-${previewNonce}`}
                      src={previewUrl}
                      controls
                      playsInline
                      preload="metadata"
                      className="max-h-full max-w-full rounded-lg"
                    />
                  </div>
                ) : viewTab === "preview" && selectedKind === "audio" && previewUrl ? (
                  <div className="flex h-full w-full flex-col items-center justify-center gap-3 p-6">
                    <div className="font-mono text-xs text-[var(--muted)]">{selectedPath}</div>
                    <audio key={`${previewUrl}-${previewNonce}`} src={previewUrl} controls className="w-full max-w-md" />
                  </div>
                ) : viewTab === "preview" && selectedKind === "pdf" && previewUrl ? (
                  <iframe
                    key={`${previewUrl}-${previewNonce}`}
                    title={selectedPath}
                    src={previewUrl}
                    className="h-full w-full border-0 bg-white"
                  />
                ) : selectedKind === "office" ? (
                  <OfficePreview
                    path={selectedPath}
                    projectId={pid || undefined}
                    lang={lang}
                    onDownload={() => {
                      if (!selectedPath) return;
                      const a = document.createElement("a");
                      a.href = downloadFileUrl(selectedPath);
                      a.download = selectedPath.split("/").pop() || "file";
                      a.click();
                    }}
                  />
                ) : !isBinaryMedia && fileLoadError ? (
                  <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center text-xs">
                    <p className="font-semibold text-[var(--danger)]">
                      {ru ? "Не удалось прочитать файл" : "Failed to load file"}
                    </p>
                    <p className="max-w-md font-mono break-all text-[var(--muted)]">{fileLoadError}</p>
                    <button
                      type="button"
                      onClick={() => void reloadCurrentFile()}
                      className="inline-flex min-h-6 cursor-pointer items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 font-medium text-[var(--text)] hover:border-[var(--accent)]"
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      <span>{ru ? "Повторить" : "Retry"}</span>
                    </button>
                  </div>
                ) : !isBinaryMedia && fileLoading ? (
                  <div className="flex h-full items-center justify-center gap-2 text-xs text-[var(--muted)]">
                    <RefreshCw className="h-4 w-4 animate-spin text-[var(--accent)]" />
                    <span>{ru ? "Загрузка файла…" : "Loading file…"}</span>
                  </div>
                ) : viewTab === "preview" && selectedKind === "json" ? (
                  <div className="h-full overflow-auto bg-[var(--surface)] p-4">
                    <pre className="font-mono text-xs leading-relaxed text-[var(--text)] whitespace-pre-wrap break-words">
                      {(() => {
                        try {
                          return JSON.stringify(JSON.parse(fileContent), null, 2);
                        } catch {
                          return fileContent;
                        }
                      })()}
                    </pre>
                  </div>
                ) : viewTab === "preview" && selectedKind === "markdown" ? (
                  <div className="h-full overflow-y-auto p-4">
                    <MarkdownView text={fileContent} lang={lang} />
                  </div>
                ) : viewTab === "preview" && previewUrl ? (
                  <iframe
                    key={`${previewUrl}-${previewNonce}`}
                    title="Project Sandbox Preview"
                    src={previewUrl}
                    sandbox="allow-scripts allow-forms"
                    className="h-full w-full border-0 bg-white"
                  />
                ) : (
                  <textarea
                    aria-label={ru ? "Редактор кода файла" : "File source editor"}
                    value={fileContent}
                    onChange={(e) => {
                      setFileContent(e.target.value);
                      setDirty(true);
                    }}
                    spellCheck={false}
                    className="h-full w-full resize-none bg-[var(--surface)] p-3 font-mono text-xs leading-relaxed text-[var(--text)] focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--accent)]"
                  />
                )}
              </div>
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col">
          {!artifact ? (
            <div className="flex flex-1 flex-col items-center justify-center p-6 text-center text-sm text-[var(--muted)]">
              <Code2 className="mb-2 h-8 w-8 opacity-50" />
              <p>
                {ru
                  ? "Нажмите «В Холст» на любом блоке кода или ответе в чате, чтобы открыть предпросмотр."
                  : "Click Open Canvas on any code block or response to inspect & preview it here."}
              </p>
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-[var(--border)] bg-[var(--surface-2)] px-3.5 py-2 text-xs">
                <div className="min-w-0 truncate font-mono font-medium text-[var(--text)]">
                  {artifact.title} · {artifact.language || "text"}
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={async () => {
                      const ok = await copyText(artifact.content);
                      if (ok) {
                        setCopied(true);
                        setTimeout(() => setCopied(false), 1500);
                      } else {
                        toast.error(ru ? "Не удалось скопировать" : "Copy failed");
                      }
                    }}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-[var(--text-2)]"
                  >
                    {copied ? <Check className="h-3.5 w-3.5 text-[var(--ok)]" /> : <Copy className="h-3.5 w-3.5" />}
                    <span>{copied ? (ru ? "Готово" : "Copied") : ru ? "Копировать" : "Copy"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleDownloadSnippet}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 py-1 text-[var(--on-accent)]"
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>{ru ? "Скачать" : "Download"}</span>
                  </button>
                </div>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto p-3.5">
                {isHtmlOrSvgSnippet ? (
                  <iframe
                    title="Canvas HTML Preview"
                    sandbox="allow-scripts allow-forms"
                    srcDoc={artifact.content}
                    className="h-full min-h-[380px] w-full rounded-xl border border-[var(--border)] bg-white"
                  />
                ) : isChartSnippet ? (
                  <ChartBlock raw={artifact.content} lang={lang} />
                ) : isMermaidSnippet ? (
                  <MermaidBlock code={artifact.content} lang={lang} />
                ) : artifact.language === "markdown" || artifact.language === "md" ? (
                  <MarkdownView text={artifact.content} lang={lang} activeProjectId={pid || undefined} />
                ) : (
                  <pre className="overflow-x-auto rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 font-mono text-xs leading-relaxed text-[var(--text)]">
                    <code>{artifact.content}</code>
                  </pre>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </aside>
    </>
  );
}
