"use client";

import React, { useEffect, useRef, useState } from "react";
import { Cloud, Folder, FolderOpen, FolderPlus, Monitor, Plus, X, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useFocusTrap } from "@/lib/use-focus-trap";
import type { FsDirEntry, ProjectItem, UiLang } from "@/lib/types";

interface ProjectCreateModalProps {
  open: boolean;
  lang: UiLang;
  userRole?: string;
  initialKind?: "local" | "remote";
  editingProject?: ProjectItem | null;
  onClose: () => void;
  onSaved: (project: ProjectItem) => void;
}

export function ProjectCreateModal({
  open,
  lang,
  userRole = "admin",
  initialKind = "local",
  editingProject,
  onClose,
  onSaved,
}: ProjectCreateModalProps) {
  const ru = lang !== "en";
  const canRemote = userRole === "admin";
  const [kind, setKind] = useState<"local" | "remote">(canRemote ? initialKind : "local");
  const [name, setName] = useState("");
  const [sshHost, setSshHost] = useState("hardpro-llm");
  const [workspacePath, setWorkspacePath] = useState("");
  const [instructions, setInstructions] = useState("");
  const [showBrowser, setShowBrowser] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  const [currentDir, setCurrentDir] = useState("");
  const [parentDir, setParentDir] = useState("");
  const [dirs, setDirs] = useState<FsDirEntry[]>([]);
  const [newFolderName, setNewFolderName] = useState("");
  const [saving, setSaving] = useState(false);
  const dialogRef = useRef<HTMLDivElement>(null);
  useFocusTrap(dialogRef, open);

  useEffect(() => {
    if (!open) return;
    if (editingProject) {
      setKind(canRemote && editingProject.kind === "remote" ? "remote" : "local");
      setName(editingProject.name || "");
      setSshHost(editingProject.ssh_host || "hardpro-llm");
      setWorkspacePath(editingProject.workspace_path || "");
      setInstructions(editingProject.instructions || "");
    } else {
      setKind(canRemote ? initialKind : "local");
      setName("");
      setSshHost("hardpro-llm");
      setWorkspacePath("");
      setInstructions("");
    }
    setShowBrowser(false);
    setNewFolderName("");
  }, [open, initialKind, editingProject, canRemote]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const loadDirs = async (targetPath = "") => {
    setBrowsing(true);
    try {
      const res = await api.browseDirs(kind, targetPath, sshHost.trim());
      setCurrentDir(res.current);
      setParentDir(res.parent || "");
      setDirs(res.dirs || []);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setBrowsing(false);
    }
  };

  const handleOpenBrowser = () => {
    setShowBrowser(true);
    void loadDirs(workspacePath.trim());
  };

  const handleCreateSubfolder = async () => {
    const clean = newFolderName.trim();
    if (!clean || !currentDir) return;
    const sep = kind === "local" && currentDir.includes("\\") ? "\\" : "/";
    const full = `${currentDir.replace(/[\\/]+$/, "")}${sep}${clean}`;
    try {
      const res = await api.makeDir({ path: full, kind, ssh_host: kind === "remote" ? sshHost.trim() : "" });
      setNewFolderName("");
      setWorkspacePath(res.path);
      if (!name.trim()) setName(clean);
      await loadDirs(currentDir);
      toast.success(ru ? `Папка создана: ${res.path}` : `Folder created: ${res.path}`);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const submit = async (skipFolder: boolean) => {
    const fallbackName =
      name.trim() ||
      (workspacePath.trim() ? workspacePath.trim().split(/[\\/]/).filter(Boolean).pop() : "") ||
      (ru ? "Новый проект" : "New Project");

    setSaving(true);
    try {
      if (editingProject) {
        const res = await api.updateProject(editingProject.id, {
          name: fallbackName,
          instructions,
          kind,
          workspace_path: skipFolder ? "" : workspacePath.trim(),
          ssh_host: kind === "remote" ? sshHost.trim() : "",
        });
        toast.success(ru ? "Проект обновлён" : "Project updated");
        onSaved(res.project);
        onClose();
      } else {
        const res = await api.createProject({
          name: fallbackName,
          description: "",
          instructions,
          tone: "balanced",
          kind,
          workspace_path: skipFolder ? "" : workspacePath.trim(),
          ssh_host: kind === "remote" ? sshHost.trim() : "",
          create_dir: !skipFolder,
          skip_workspace: skipFolder,
        });
        toast.success(ru ? `Проект «${res.project.name}» создан` : `Project "${res.project.name}" created`);
        onSaved(res.project);
        onClose();
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-[2px]">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="project-modal-title"
        className="miyori-card max-h-[90dvh] w-full max-w-lg overflow-y-auto overscroll-contain border border-[var(--border)] bg-[var(--surface)] p-5 shadow-2xl"
      >
        <div className="flex items-center justify-between pb-3">
          <h2 id="project-modal-title" className="text-base font-semibold text-[var(--text)]">
            {editingProject ? (ru ? "Настройки проекта" : "Project settings") : ru ? "Создать проект" : "Create project"}
          </h2>
          <button
            type="button"
            aria-label={ru ? "Закрыть окно проекта" : "Close modal"}
            onClick={onClose}
            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-lg p-1 text-[var(--muted)] hover:text-[var(--text)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Antigravity/Gemini style segmented selector */}
        <div className="grid grid-cols-2 gap-1 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-1">
          <button
            type="button"
            onClick={() => {
              setKind("local");
              setShowBrowser(false);
            }}
            className={`flex cursor-pointer items-center justify-center gap-2 rounded-lg py-2 text-xs font-medium transition-colors ${
              kind === "local"
                ? "bg-[var(--surface)] text-[var(--text)] shadow-xs border border-[var(--border)]"
                : "text-[var(--muted)] hover:text-[var(--text)]"
            }`}
          >
            <Monitor className="h-3.5 w-3.5" />
            <span>{ru ? "Этот компьютер" : "This host"}</span>
          </button>
          <button
            type="button"
            disabled={!canRemote}
            onClick={() => {
              if (!canRemote) return;
              setKind("remote");
              setShowBrowser(false);
            }}
            className={`flex cursor-pointer items-center justify-center gap-2 rounded-lg py-2 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
              kind === "remote"
                ? "bg-[var(--surface)] text-[var(--text)] shadow-xs border border-[var(--border)]"
                : "text-[var(--muted)] hover:text-[var(--text)]"
            }`}
          >
            <Cloud className="h-3.5 w-3.5" />
            <span>{ru ? "Удалённый (админ)" : "Remote SSH (admin)"}</span>
          </button>
        </div>

        <div className="mt-4 space-y-3 text-sm">
          <div>
            <label htmlFor="proj-name-input" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
              {ru ? "Название проекта" : "Project name"}
            </label>
            <input
              id="proj-name-input"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={ru ? "Например: Сайт компании или Бот 1С" : "e.g. Company Web App or 1C Helper"}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
            />
          </div>

          {kind === "remote" && (
            <div>
              <label htmlFor="proj-ssh-input" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
                {ru ? "SSH-хост (алиас из ~/.ssh/config или user@host)" : "SSH host alias or user@host"}
              </label>
              <input
                id="proj-ssh-input"
                value={sshHost}
                onChange={(e) => setSshHost(e.target.value)}
                placeholder="hardpro-llm"
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 font-mono text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
              />
            </div>
          )}

          <div>
            <div className="mb-1 flex items-center justify-between">
              <label htmlFor="proj-ws-input" className="text-xs font-medium text-[var(--text-2)]">
                {ru ? "Выбрать папку или папки" : "Select workspace folder"}
              </label>
              <span className="text-[11px] text-[var(--muted)]">
                {kind === "remote"
                  ? ru
                    ? "Создастся прямо на сервере"
                    : "Created on remote server"
                  : ru
                    ? "Хранится на сервере Miyori"
                    : "Stored on Miyori server"}
              </span>
            </div>

            <div className="flex gap-2">
              <input
                id="proj-ws-input"
                value={workspacePath}
                onChange={(e) => setWorkspacePath(e.target.value)}
                placeholder={
                  kind === "remote"
                    ? "/home/hp_local_llm/miyori-workspaces/my-project"
                    : ru
                      ? "Автоматически (или укажите/выберите папку)"
                      : "Auto-allocated or browse folder"
                }
                className="min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 font-mono text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
              />
              <button
                type="button"
                onClick={handleOpenBrowser}
                className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs font-medium text-[var(--text)] hover:border-[var(--accent)]"
              >
                <Plus className="h-3.5 w-3.5 text-[var(--accent)]" />
                <span>{ru ? "Добавить папку" : "Browse"}</span>
              </button>
            </div>
          </div>

          {showBrowser && (
            <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--surface-2)] p-3 text-xs">
              <div className="mb-2 flex items-center justify-between gap-2">
                <div className="min-w-0 flex-1 truncate font-mono text-[var(--text)]" title={currentDir}>
                  {currentDir || "…"}
                </div>
                {parentDir && (
                  <button
                    type="button"
                    onClick={() => void loadDirs(parentDir)}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 hover:border-[var(--accent)]"
                  >
                    <FolderOpen className="h-3 w-3" />
                    <span>..</span>
                  </button>
                )}
              </div>

              {browsing ? (
                <div className="flex items-center gap-2 py-4 text-[var(--muted)]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>{ru ? "Загрузка каталогов…" : "Loading folders…"}</span>
                </div>
              ) : (
                <div className="max-h-36 space-y-1 overflow-y-auto pr-1">
                  {dirs.map((d) => (
                    <div
                      key={d.path}
                      className="flex items-center justify-between rounded-lg px-2 py-1 hover:bg-[var(--surface)]"
                    >
                      <button
                        type="button"
                        onClick={() => void loadDirs(d.path)}
                        className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left text-[var(--text)]"
                      >
                        <Folder className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                        <span className="truncate">{d.name}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setWorkspacePath(d.path);
                          if (!name.trim()) setName(d.name);
                          setShowBrowser(false);
                        }}
                        className="cursor-pointer rounded px-2 py-0.5 text-[11px] font-medium text-[var(--accent)] hover:bg-[var(--accent-soft)]"
                      >
                        {ru ? "Выбрать" : "Pick"}
                      </button>
                    </div>
                  ))}
                  {dirs.length === 0 && (
                    <div className="py-2 text-center text-[var(--muted)]">
                      {ru ? "Нет подпапок" : "No subdirectories"}
                    </div>
                  )}
                </div>
              )}

              <div className="mt-2 flex gap-1.5 border-t border-[var(--border)] pt-2">
                <input
                  aria-label={ru ? "Имя новой папки" : "New folder name"}
                  value={newFolderName}
                  onChange={(e) => setNewFolderName(e.target.value)}
                  placeholder={ru ? "Имя новой папки..." : "New folder name..."}
                  className="min-w-0 flex-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
                />
                <button
                  type="button"
                  onClick={handleCreateSubfolder}
                  disabled={!newFolderName.trim() || !currentDir}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2.5 py-1 font-medium text-[var(--accent)] disabled:opacity-45"
                >
                  <FolderPlus className="h-3.5 w-3.5" />
                  <span>{ru ? "Создать" : "Create"}</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (currentDir) {
                      setWorkspacePath(currentDir);
                      setShowBrowser(false);
                    }
                  }}
                  className="cursor-pointer rounded-lg bg-[var(--accent)] px-2.5 py-1 font-medium text-[var(--on-accent)]"
                >
                  {ru ? "Выбрать эту" : "Use current"}
                </button>
              </div>
            </div>
          )}

          <div>
            <label htmlFor="proj-instructions-input" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
              {ru ? "Правила и стек проекта (необязательно)" : "Project instructions / stack rules (optional)"}
            </label>
            <textarea
              id="proj-instructions-input"
              rows={2}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder={
                ru
                  ? "Например: Собирай готовые .html/.js файлы в папке проекта, проверяй тесты pytest..."
                  : "e.g. Build working files inside project workspace, run pytest after edits..."
              }
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
            />
          </div>
        </div>

        <div className="mt-5 flex items-center justify-end gap-2">
          {!editingProject && (
            <button
              type="button"
              disabled={saving}
              onClick={() => void submit(true)}
              className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-2 text-xs font-medium text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--text)]"
            >
              {ru ? "Пропустить" : "Skip"}
            </button>
          )}
          <button
            type="button"
            disabled={saving}
            onClick={() => void submit(false)}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-[var(--on-accent)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            <span>
              {editingProject ? (ru ? "Сохранить" : "Save") : ru ? "Создать проект" : "Create project"}
            </span>
          </button>
        </div>
      </div>
    </div>
  );
}
