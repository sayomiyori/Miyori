"use client";

import React, { useState } from "react";
import { Brain, Plus, Search, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { MemoryItem, ProjectItem } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

interface MemoryViewProps {
  memories: MemoryItem[];
  projects: ProjectItem[];
  onRefresh: () => Promise<void>;
}

export function MemoryView({ memories, projects, onRefresh }: MemoryViewProps) {
  const lang = usePrefsStore((s) => s.lang);
  const ru = lang !== "en";
  const [content, setContent] = useState("");
  const [scope, setScope] = useState("global");
  const [category, setCategory] = useState("general");
  const [filterCat, setFilterCat] = useState("all");
  const [query, setQuery] = useState("");

  const categories = [
    { id: "general", label: ru ? "Общее" : "General" },
    { id: "profile", label: ru ? "Профиль" : "Profile" },
    { id: "project", label: ru ? "Проект" : "Project" },
    { id: "session", label: ru ? "Сессия" : "Session" },
    { id: "procedural", label: ru ? "Процедуры" : "Procedural" },
  ];

  const catLabel = (c?: string) => categories.find((x) => x.id === (c || "general"))?.label || c || "general";
  const q = query.trim().toLowerCase();
  const visibleMemories = memories.filter((m) => {
    if (filterCat !== "all" && (m.category || "general") !== filterCat) return false;
    if (!q) return true;
    return (
      m.content.toLowerCase().includes(q) ||
      (m.category || "general").toLowerCase().includes(q) ||
      (m.scope || "global").toLowerCase().includes(q)
    );
  });

  const add = async () => {
    if (!content.trim()) return;
    try {
      await api.addMemory({ content: content.trim(), scope, category });
      setContent("");
      await onRefresh();
      toast.success(ru ? "Запись добавлена в Память" : "Memory saved");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const toggle = async (m: MemoryItem) => {
    try {
      await api.updateMemory(m.id, { enabled: !m.enabled });
      await onRefresh();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const drop = async (m: MemoryItem) => {
    if (
      typeof window !== "undefined" &&
      !window.confirm(ru ? `Удалить запись памяти «${m.content.slice(0, 60)}»?` : `Delete memory "${m.content.slice(0, 60)}"?`)
    ) {
      return;
    }
    try {
      await api.deleteMemory(m.id);
      await onRefresh();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="h-full overflow-y-auto bg-[var(--bg)] p-4 sm:p-6">
      <div className="mx-auto max-w-4xl space-y-6">
        <div>
          <h1 className="text-xl font-semibold text-[var(--text)]">
            {ru ? "Явная память аккаунта" : "Explicit Memory"}
          </h1>
          <p className="text-sm text-[var(--muted)]">
            {ru
              ? "Каждый активный факт прозрачно передаётся агенту. Никаких скрытых сокращений и строгий контекст 512K."
              : "Every enabled memory item is transparently injected into the agent context. Zero hidden truncation."}
          </p>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void add();
          }}
          className="miyori-card flex flex-col gap-3 border border-[var(--border)] bg-[var(--surface)] p-4 sm:flex-row"
        >
          <input
            aria-label={ru ? "Факт или правило памяти" : "Memory fact or rule"}
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder={
              ru
                ? "Факт или правило (например: Не менять боевую базу 1С без подтверждения)"
                : "Fact or rule to remember (e.g. Never execute writes on 1C production DB)"
            }
            className="flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
          />
          <select
            aria-label={ru ? "Область памяти" : "Memory scope"}
            value={scope}
            onChange={(e) => setScope(e.target.value)}
            className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)]"
          >
            <option value="global">{ru ? "Общая (все чаты)" : "Global"}</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {ru ? "Проект" : "Project"}: {p.name}
              </option>
            ))}
          </select>
          <select
            aria-label={ru ? "Категория памяти" : "Memory category"}
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)]"
          >
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label}
              </option>
            ))}
          </select>
          <button
            type="submit"
            disabled={!content.trim()}
            className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-sm font-medium text-[var(--on-accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45"
          >
            <Plus className="h-4 w-4" />
            <span>{ru ? "Добавить" : "Add"}</span>
          </button>
        </form>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              aria-pressed={filterCat === "all"}
              onClick={() => setFilterCat("all")}
              className={`cursor-pointer rounded-lg border px-2.5 py-1 text-xs ${
                filterCat === "all"
                  ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
              }`}
            >
              {ru ? `Все (${memories.length})` : `All (${memories.length})`}
            </button>
            {categories.map((c) => (
              <button
                key={c.id}
                type="button"
                aria-pressed={filterCat === c.id}
                onClick={() => setFilterCat(c.id)}
                className={`cursor-pointer rounded-lg border px-2.5 py-1 text-xs ${
                  filterCat === c.id
                    ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                    : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
                }`}
              >
                {c.label}
              </button>
            ))}
          </div>
          <div className="relative ml-auto min-w-[180px] flex-1 sm:max-w-xs">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--muted)]" />
            <input
              aria-label={ru ? "Поиск по памяти" : "Search memories"}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={ru ? "Поиск по фактам..." : "Search memories..."}
              className="h-7 w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] pl-8 pr-2 text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
            />
          </div>
        </div>

        <div className="space-y-2">
          {visibleMemories.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-[var(--border)] p-8 text-center text-sm text-[var(--muted)]">
              <Brain className="mx-auto mb-2 h-6 w-6 opacity-50" />
              {q
                ? ru
                  ? "Ничего не найдено по вашему запросу"
                  : "No memories match your search"
                : ru
                  ? "Сохранённых фактов пока нет"
                  : "No saved memories"}
            </div>
          ) : (
            visibleMemories.map((m) => (
              <div
                key={m.id}
                className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 font-mono text-xs text-[var(--muted)]">
                    <span className="rounded bg-[var(--accent-soft)] px-1.5 py-0.5 text-[var(--accent)]">
                      {m.scope}
                    </span>
                    <span className="rounded border border-[var(--border)] px-1.5 py-0.5 text-[var(--text-2)]">
                      {catLabel(m.category)}
                    </span>
                    <span>{m.enabled ? (ru ? "активно" : "active") : ru ? "на паузе" : "paused"}</span>
                  </div>
                  <p className={`mt-1 text-sm ${m.enabled ? "text-[var(--text)]" : "text-[var(--muted)] line-through"}`}>
                    {m.content}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => toggle(m)}
                    className="cursor-pointer rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
                  >
                    {m.enabled ? (ru ? "Пауза" : "Pause") : ru ? "Включить" : "Enable"}
                  </button>
                  <button
                    type="button"
                    aria-label={
                      ru
                        ? `Удалить запись памяти: ${m.content.slice(0, 60)}`
                        : `Delete memory: ${m.content.slice(0, 60)}`
                    }
                    onClick={() => void drop(m)}
                    className="cursor-pointer rounded p-1.5 min-h-6 min-w-6 text-[var(--muted)] hover:text-[var(--danger)]"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
