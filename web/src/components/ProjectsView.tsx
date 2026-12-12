"use client";

import React, { useState } from "react";
import { FolderPlus, FolderOpen, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { ProjectItem, TonePreset } from "@/lib/types";

interface ProjectsViewProps {
  projects: ProjectItem[];
  activeProjectId: string;
  onSelectProject: (id: string) => void;
  onRefresh: () => Promise<void>;
}

export function ProjectsView({
  projects,
  activeProjectId,
  onSelectProject,
  onRefresh,
}: ProjectsViewProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [instructions, setInstructions] = useState("");
  const [tone, setTone] = useState<TonePreset>("balanced");
  const [saving, setSaving] = useState(false);

  const create = async () => {
    if (!name.trim()) return;
    setSaving(true);
    try {
      const res = await api.createProject({ name, description, instructions, tone });
      toast.success(`Project "${res.project.name}" created`);
      setName("");
      setDescription("");
      setInstructions("");
      onSelectProject(res.project.id);
      await onRefresh();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const drop = async (pid: string) => {
    try {
      await api.deleteProject(pid);
      if (activeProjectId === pid) onSelectProject("");
      await onRefresh();
      toast.success("Project removed");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="h-full overflow-y-auto bg-[var(--bg)] p-4 sm:p-6">
      <div className="mx-auto max-w-4xl space-y-6">
        <div>
          <h1 className="text-xl font-semibold text-[var(--text)]">Projects</h1>
          <p className="text-sm text-[var(--muted)]">
            Isolate system instructions, response mood, threads, and project-scoped memories — similar to Claude Projects &amp; ChatGPT Workspaces.
          </p>
        </div>

        <div className="space-y-3 rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Project name (e.g. 1C Warehouse Analytics)"
              className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
            />
            <select
              value={tone}
              onChange={(e) => setTone(e.target.value as TonePreset)}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)]"
            >
              <option value="balanced">Default mood: Balanced</option>
              <option value="concise">Default mood: Concise</option>
              <option value="technical">Default mood: Engineering</option>
              <option value="business_1c">Default mood: 1C Business</option>
              <option value="creative">Default mood: Creative</option>
            </select>
          </div>
          <input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Short description"
            className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
          />
          <textarea
            rows={3}
            value={instructions}
            onChange={(e) => setInstructions(e.target.value)}
            placeholder="Project instructions injected on every turn in this project..."
            className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
          />
          <button
            type="button"
            disabled={saving || !name.trim()}
            onClick={create}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-sm font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-45"
          >
            <FolderPlus className="h-4 w-4" />
            <span>Create Project</span>
          </button>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <button
            type="button"
            onClick={() => onSelectProject("")}
            className={`cursor-pointer rounded-2xl border p-4 text-left transition-colors ${
              activeProjectId === ""
                ? "border-[var(--accent)] bg-[var(--accent-soft)]"
                : "border-[var(--border)] bg-[var(--surface)] hover:border-[var(--border-strong)]"
            }`}
          >
            <div className="flex items-center gap-2 font-medium text-[var(--text)]">
              <FolderOpen className="h-4 w-4 text-[var(--accent)]" />
              <span>All Threads (No Project Filter)</span>
            </div>
            <p className="mt-1 text-xs text-[var(--muted)]">Uses global memories and selected composer mood.</p>
          </button>

          {projects.map((p) => {
            const active = activeProjectId === p.id;
            return (
              <div
                key={p.id}
                className={`rounded-2xl border p-4 transition-colors ${
                  active
                    ? "border-[var(--accent)] bg-[var(--accent-soft)]"
                    : "border-[var(--border)] bg-[var(--surface)]"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => onSelectProject(p.id)}
                    className="cursor-pointer text-left font-medium text-[var(--text)] hover:text-[var(--accent)]"
                  >
                    {p.name}
                  </button>
                  <button
                    type="button"
                    aria-label="Delete project"
                    onClick={() => drop(p.id)}
                    className="cursor-pointer rounded p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
                {p.description && <p className="mt-1 text-xs text-[var(--text-2)]">{p.description}</p>}
                <div className="mt-2 flex items-center gap-2 text-[11px] font-mono text-[var(--muted)]">
                  <span>mood: {p.tone}</span>
                  {p.instructions && <span>· {p.instructions.length} chars rules</span>}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
