"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Archive,
  Check,
  Code2,
  Copy,
  Download,
  Eye,
  FileCode2,
  FolderArchive,
  RefreshCw,
  Save,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { ArtifactItem, ProjectItem, UiLang, WorkspaceFileEntry } from "@/lib/types";
import { ChartBlock } from "./ChartBlock";
import { MarkdownView } from "./MarkdownView";
import { MermaidBlock } from "./MermaidBlock";

interface ArtifactDrawerProps {
  open: boolean;
  lang: UiLang;
  mode: "files" | "snippet";
  onModeChange: (m: "files" | "snippet") => void;
  artifact: ArtifactItem | null;
  project?: ProjectItem | null;
  refreshSignal?: number;
  onClose: () => void;
}

export function ArtifactDrawer({
  open,
  lang,
  mode,
  onModeChange,
  artifact,
  project,
  refreshSignal = 0,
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
  const [filesError, setFilesError] = useState("");

  const [selectedPath, setSelectedPath] = useState("");
  const [fileContent, setFileContent] = useState("");
  const [dirty, setDirty] = useState(false);
  const [viewTab, setViewTab] = useState<"preview" | "code">("code");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setSelectedPath("");
    setFileContent("");
    setDirty(false);
    setFilesError("");
  }, [pid]);

  const refreshFiles = useCallback(async () => {
    setLoadingFiles(true);
    setFilesError("");
    try {
      const res = await api.listProjectFiles(pid || undefined);
      setFiles(res.files || []);
      setEntryHtml(res.entry_html || "");
      setPreviewToken(res.preview_token || "");
      setPreviewUser(res.preview_user || "");
      setWsRoot(res.root || "");
      if (res.entry_html && !selectedPath) {
        setSelectedPath(res.entry_html);
        setViewTab("preview");
      } else if (res.files?.length && !selectedPath) {
        setSelectedPath(res.files[0].path);
      }
    } catch (err) {
      setFiles([]);
      setFilesError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingFiles(false);
    }
  }, [pid, selectedPath]);

  useEffect(() => {
    if (!open || mode !== "files") return;
    void refreshFiles();
  }, [open, mode, refreshSignal, refreshFiles]);

  useEffect(() => {
    if (!open || mode !== "files" || !selectedPath) return;
    let cancelled = false;
    api
      .readProjectFile(selectedPath, pid || undefined)
      .then((res) => {
        if (!cancelled) {
          setFileContent(res.content || "");
          setDirty(false);
        }
      })
      .catch(() => {
        if (!cancelled) setFileContent("");
      });
    return () => {
      cancelled = true;
    };
  }, [open, mode, selectedPath, pid, refreshSignal]);

  if (!open) return null;

  const isHtmlOrSvgSnippet = Boolean(
    artifact && /^(html|htm|svg|xml)$/i.test(artifact.language.trim()),
  );
  const isChartSnippet = Boolean(
    artifact && /^(chart|json:chart)$/i.test(artifact.language.trim()),
  );
  const isMermaidSnippet = Boolean(
    artifact && /^mermaid$/i.test(artifact.language.trim()),
  );

  const selectedIsHtml = Boolean(
    selectedPath && /\.(html?|svg)$/i.test(selectedPath.trim()),
  );

  const previewUrl = (() => {
    if (!previewToken) return "";
    const target = selectedIsHtml ? selectedPath : entryHtml;
    if (!target) return "";
    const encodedTarget = target.split("/").map(encodeURIComponent).join("/");
    if (pid) {
      return `/agent/api/projects/${encodeURIComponent(pid)}/preview/${encodeURIComponent(previewToken)}/${encodedTarget}`;
    }
    if (previewUser) {
      return `/agent/api/workspace/preview/${encodeURIComponent(previewUser)}/${encodeURIComponent(previewToken)}/${encodedTarget}`;
    }
    return "";
  })();

  const zipUrl = pid ? `/agent/api/projects/${encodeURIComponent(pid)}/archive.zip` : "/agent/api/workspace/archive.zip";

  const downloadFileUrl = (p: string) =>
    pid
      ? `/agent/api/projects/${encodeURIComponent(pid)}/file?path=${encodeURIComponent(p)}&download=1`
      : `/agent/api/workspace/file?path=${encodeURIComponent(p)}&download=1`;

  const handleSaveEditedFile = async () => {
    if (!selectedPath) return;
    try {
      await api.saveProjectFile(selectedPath, fileContent, pid || undefined);
      setDirty(false);
      toast.success(ru ? `Сохранено: ${selectedPath}` : `Saved: ${selectedPath}`);
      await refreshFiles();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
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

  return (
    <aside className="fixed inset-0 z-40 flex flex-col border-l border-[var(--border)] bg-[var(--surface)] shadow-2xl lg:static lg:z-auto lg:w-[460px] xl:w-[540px] lg:shrink-0">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-[var(--border)] px-3.5 py-2.5">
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
            onClick={() => onModeChange("snippet")}
            className={`flex cursor-pointer items-center gap-1.5 rounded-lg px-2.5 py-1 font-medium ${
              mode === "snippet" ? "bg-[var(--surface)] text-[var(--accent)] shadow-xs" : "text-[var(--muted)]"
            }`}
          >
            <Code2 className="h-3.5 w-3.5" />
            <span>{ru ? "Холст" : "Canvas"}</span>
          </button>
        </div>

        <button
          type="button"
          onClick={onClose}
          aria-label="Close drawer"
          className="cursor-pointer rounded-lg p-1.5 text-[var(--muted)] hover:text-[var(--text)]"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {mode === "files" ? (
        <div className="flex min-h-0 flex-1 flex-col">
          {/* Project path + ZIP action bar */}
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
              <button
                type="button"
                onClick={() => void refreshFiles()}
                title={ru ? "Обновить список файлов" : "Refresh files"}
                className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] p-1.5 text-[var(--text-2)] hover:border-[var(--accent)]"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loadingFiles ? "animate-spin" : ""}`} />
              </button>
              <a
                href={zipUrl}
                download
                className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent)] px-2.5 py-1.5 text-xs font-medium text-white hover:bg-[var(--accent-hover)]"
              >
                <Archive className="h-3.5 w-3.5" />
                <span>.zip</span>
              </a>
            </div>
          </div>

          {filesError ? (
            <div className="m-4 rounded-xl border border-[var(--danger)]/40 bg-[var(--accent-soft)] p-4 text-xs text-[var(--danger)]">
              <div className="font-semibold">{ru ? "Не удалось загрузить файлы проекта" : "Failed to load project files"}</div>
              <div className="mt-1 font-mono break-all">{filesError}</div>
            </div>
          ) : files.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center p-6 text-center text-sm text-[var(--muted)]">
              <FileCode2 className="mb-2 h-8 w-8 opacity-50" />
              <p>{ru ? "В рабочей папке проекта пока нет файлов." : "No project files yet in this workspace."}</p>
              <p className="mt-1 text-xs">
                {ru
                  ? "Попросите агента собрать проект (например: /build Собери сайт-калькулятор в index.html), и файлы появятся здесь автоматически."
                  : "Ask the agent to build a project (e.g. /build Build an interactive calculator in index.html) and files will appear here."}
              </p>
            </div>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col">
              {/* File chips */}
              <div className="flex max-h-28 flex-wrap gap-1.5 overflow-y-auto border-b border-[var(--border)] p-2.5">
                {files.map((f) => (
                  <button
                    key={f.path}
                    type="button"
                    onClick={() => {
                      setSelectedPath(f.path);
                      if (/\.(html?|svg)$/i.test(f.path)) setViewTab("preview");
                      else setViewTab("code");
                    }}
                    className={`inline-flex cursor-pointer items-center gap-1 rounded-lg border px-2 py-1 font-mono text-xs ${
                      selectedPath === f.path
                        ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                    }`}
                  >
                    <span>{f.path}</span>
                  </button>
                ))}
              </div>

              {/* View mode switch + Download/Save */}
              <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-1.5 text-xs">
                <div className="flex items-center gap-1">
                  {previewUrl && (
                    <button
                      type="button"
                      onClick={() => setViewTab("preview")}
                      className={`inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 font-medium ${
                        viewTab === "preview" ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--muted)]"
                      }`}
                    >
                      <Eye className="h-3.5 w-3.5" />
                      <span>{ru ? "Живое превью" : "Live Preview"}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setViewTab("code")}
                    className={`inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 font-medium ${
                      viewTab === "code" || !previewUrl ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--muted)]"
                    }`}
                  >
                    <Code2 className="h-3.5 w-3.5" />
                    <span>{ru ? "Код файла" : "Source"}</span>
                  </button>
                </div>

                <div className="flex items-center gap-1.5">
                  {dirty && (
                    <button
                      type="button"
                      onClick={handleSaveEditedFile}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[var(--ok)] px-2 py-1 text-white"
                    >
                      <Save className="h-3.5 w-3.5" />
                      <span>{ru ? "Сохранить" : "Save"}</span>
                    </button>
                  )}
                  {selectedPath && (
                    <a
                      href={downloadFileUrl(selectedPath)}
                      download
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1 text-[var(--text-2)] hover:border-[var(--accent)]"
                    >
                      <Download className="h-3.5 w-3.5" />
                      <span>{selectedPath.split("/").pop()}</span>
                    </a>
                  )}
                </div>
              </div>

              {/* Content area */}
              <div className="min-h-0 flex-1 overflow-hidden">
                {viewTab === "preview" && previewUrl ? (
                  <iframe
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
              <div className="flex items-center justify-between border-b border-[var(--border)] bg-[var(--surface-2)] px-3.5 py-2 text-xs">
                <div className="min-w-0 truncate font-mono font-medium text-[var(--text)]">
                  {artifact.title} · {artifact.language || "text"}
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      navigator.clipboard?.writeText(artifact.content);
                      setCopied(true);
                      setTimeout(() => setCopied(false), 1500);
                    }}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-[var(--text-2)]"
                  >
                    {copied ? <Check className="h-3.5 w-3.5 text-[var(--ok)]" /> : <Copy className="h-3.5 w-3.5" />}
                    <span>{copied ? (ru ? "Готово" : "Copied") : ru ? "Копировать" : "Copy"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleDownloadSnippet}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 py-1 text-white"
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
                  <MarkdownView text={artifact.content} />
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
  );
}
