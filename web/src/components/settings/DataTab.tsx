"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Download, Ghost } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { CtxVaultStats } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

interface DataTabProps {
  ephemeralChat: boolean;
  onToggleEphemeral: (val: boolean) => void;
  onDataChanged?: () => Promise<void>;
}

export function DataTab({ ephemeralChat, onToggleEphemeral, onDataChanged }: DataTabProps) {
  const lang = usePrefsStore((s) => s.lang);
  const ru = lang !== "en";
  const [ctxStats, setCtxStats] = useState<CtxVaultStats | null>(null);
  const [confirmClearChats, setConfirmClearChats] = useState(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadCtxStats = useCallback(async () => {
    try {
      const res = await api.getCtxStats();
      if (!mountedRef.current) return;
      setCtxStats(res);
    } catch {
      // ignore offline races
    }
  }, []);

  useEffect(() => {
    void loadCtxStats();
  }, [loadCtxStats]);

  return (
    <div className="space-y-4 text-xs">
      <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 font-semibold text-[var(--text)]">
            <Ghost className="h-4 w-4 text-[var(--accent)]" />
            <span>{ru ? "Временный чат (Режим инкогнито)" : "Temporary Chat (Incognito Mode)"}</span>
          </div>
          <input
            aria-label={ru ? "Временный чат (режим инкогнито)" : "Temporary Chat (Incognito Mode)"}
            type="checkbox"
            checked={ephemeralChat}
            onChange={(e) => onToggleEphemeral(e.target.checked)}
            className="accent-[var(--accent)]"
          />
        </div>
        <p className="mt-1.5 text-[var(--text-2)]">
          {ru
            ? "В режиме временного чата диалог идёт только в оперативной памяти браузера и не сохраняется в историю SQLite, Память и FTS5 Vault."
            : "Temporary chats run in memory only and never save to SQLite history, Memory, or FTS5."}
        </p>
      </div>

      <div className="space-y-2.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3">
          <div>
            <div className="font-semibold text-[var(--text)]">{ru ? "Экспорт всех данных аккаунта (.json)" : "Export All Account Data (.json)"}</div>
            <div className="text-[11px] text-[var(--muted)]">{ru ? "Скачать все ваши сессии, проекты и факты Памяти одним файлом" : "Download sessions, projects, and memories"}</div>
          </div>
          <a
            href="/agent/api/account/export"
            download
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 font-medium text-[var(--accent)]"
          >
            <Download className="h-3.5 w-3.5" />
            <span>{ru ? "Скачать JSON" : "Download JSON"}</span>
          </a>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3">
          <div>
            <div className="font-semibold text-[var(--text)]">{ru ? "Очистить кэш FTS5 Context Vault" : "Clear FTS5 Context Vault"}</div>
            <div className="text-[11px] text-[var(--muted)]">
              {ctxStats ? `${ctxStats.sources} ${ru ? "источников" : "sources"} · ${(ctxStats.raw_bytes / 1024).toFixed(1)} KB` : "SQLite FTS5"}
            </div>
          </div>
          <button
            type="button"
            onClick={async () => {
              try {
                const res = await api.purgeCtxIndex();
                toast.success(ru ? `Удалено источников FTS5: ${res.purged}` : `Purged ${res.purged} FTS5 sources`);
                await loadCtxStats();
              } catch (e) {
                toast.error(e instanceof Error ? e.message : String(e));
              }
            }}
            className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 font-medium text-[var(--text)] hover:border-[var(--accent)]"
          >
            {ru ? "Очистить индекс" : "Purge Vault"}
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--danger)]/40 bg-[var(--surface)] p-3">
          <div>
            <div className="font-semibold text-[var(--danger)]">{ru ? "Удалить все мои диалоги" : "Delete All My Chats"}</div>
            <div className="text-[11px] text-[var(--muted)]">{ru ? "Необратимо очищает только ваши сессии (чужие аккаунты не затрагиваются)" : "Deletes only your own sessions"}</div>
          </div>
          {!confirmClearChats ? (
            <button
              type="button"
              onClick={() => setConfirmClearChats(true)}
              className="cursor-pointer rounded-xl border border-[var(--danger)]/50 px-3 py-1.5 font-medium text-[var(--danger)]"
            >
              {ru ? "Очистить чаты..." : "Delete all..."}
            </button>
          ) : (
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={async () => {
                  try {
                    const res = await api.dropAllSessions();
                    setConfirmClearChats(false);
                    toast.success(ru ? `Удалено сессий: ${res.deleted}` : `Deleted ${res.deleted} chats`);
                    if (onDataChanged) await onDataChanged();
                  } catch (e) {
                    toast.error(e instanceof Error ? e.message : String(e));
                  }
                }}
                className="cursor-pointer rounded-xl bg-[var(--danger)] px-3 py-1.5 font-medium text-[var(--on-danger,#ffffff)]"
              >
                {ru ? "Подтвердить удаление" : "Confirm Delete"}
              </button>
              <button
                type="button"
                onClick={() => setConfirmClearChats(false)}
                className="cursor-pointer rounded-xl border border-[var(--border)] px-2.5 py-1.5"
              >
                {ru ? "Отмена" : "Cancel"}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
