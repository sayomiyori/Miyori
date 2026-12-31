"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { KeyRound, Trash2, UserPlus } from "lucide-react";
import { toast } from "sonner";
import { useShallow } from "zustand/react/shallow";
import { api } from "@/lib/api";
import type { AccountEntry, AuthUser } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

interface AccountTabProps {
  user: AuthUser | null;
}

export function AccountTab({ user }: AccountTabProps) {
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      setPref: s.setPref,
    })),
  );
  const ru = prefs.lang !== "en";

  const [users, setUsers] = useState<AccountEntry[]>([]);
  const [newUser, setNewUser] = useState("");
  const [newUserPass, setNewUserPass] = useState("");
  const [newUserDisplay, setNewUserDisplay] = useState("");
  const [curPass, setCurPass] = useState("");
  const [nextPass, setNextPass] = useState("");
  const [changingPass, setChangingPass] = useState(false);
  const [creatingUser, setCreatingUser] = useState(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadUsers = useCallback(async () => {
    if (user?.role !== "admin") return;
    try {
      const res = await api.getUsers();
      if (!mountedRef.current) return;
      setUsers(res.users || []);
    } catch {
      if (mountedRef.current) setUsers([]);
    }
  }, [user?.role]);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  const handleCreateUser = async () => {
    if (creatingUser || !newUser.trim() || newUserPass.length < 4) return;
    setCreatingUser(true);
    try {
      await api.createUser({
        username: newUser.trim(),
        password: newUserPass,
        display_name: newUserDisplay.trim() || newUser.trim(),
      });
      if (!mountedRef.current) return;
      setNewUser("");
      setNewUserPass("");
      setNewUserDisplay("");
      toast.success(ru ? "Аккаунт сотрудника создан" : "Employee account created");
      await loadUsers();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current) setCreatingUser(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 text-xs">
        <div className="font-semibold text-[var(--text)]">
          {ru ? "Текущий аккаунт:" : "Signed in as:"}{" "}
          <span className="font-mono text-[var(--accent)]">{user?.username || "miyori"}</span> (
          {user?.role === "admin" ? (ru ? "Администратор" : "Admin") : ru ? "Сотрудник" : "Member"})
        </div>
        <p className="mt-1 text-[var(--muted)]">
          {ru
            ? "Все ваши чаты, проекты и настройки оформления изолированы от других аккаунтов и синхронизируются между ПК и телефоном."
            : "Your sessions, projects, memories, and UI customization stay isolated from other users and sync across devices."}
        </p>

        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (changingPass || !curPass || nextPass.length < 4) return;
            setChangingPass(true);
            try {
              await api.changePassword(curPass, nextPass);
              if (!mountedRef.current) return;
              setCurPass("");
              setNextPass("");
              toast.success(ru ? "Пароль обновлён" : "Password updated");
            } catch (err) {
              toast.error(err instanceof Error ? err.message : String(err));
            } finally {
              if (mountedRef.current) setChangingPass(false);
            }
          }}
          className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3"
        >
          <input
            aria-label={ru ? "Текущий пароль" : "Current password"}
            type="password"
            autoComplete="current-password"
            value={curPass}
            onChange={(e) => setCurPass(e.target.value)}
            placeholder={ru ? "Текущий пароль" : "Current password"}
            className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs"
          />
          <input
            aria-label={ru ? "Новый пароль" : "New password"}
            type="password"
            autoComplete="new-password"
            value={nextPass}
            onChange={(e) => setNextPass(e.target.value)}
            placeholder={ru ? "Новый пароль (мин. 4)" : "New password"}
            className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs"
          />
          <button
            type="submit"
            disabled={changingPass || !curPass || nextPass.length < 4}
            className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 font-medium text-[var(--accent)] disabled:opacity-40"
          >
            <KeyRound className="h-3.5 w-3.5" />
            <span>{ru ? "Сменить пароль" : "Change password"}</span>
          </button>
        </form>
      </div>

      {user?.role === "admin" && (
        <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
          <div className="text-xs font-medium text-[var(--muted)]">
            {ru ? "Аккаунты сотрудников (изолированные сессии)" : "Team Accounts (Isolated Sessions)"}
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleCreateUser();
            }}
            className="grid grid-cols-1 gap-2 sm:grid-cols-4"
          >
            <input
              aria-label={ru ? "Логин нового сотрудника" : "New user login"}
              autoComplete="username"
              value={newUser}
              onChange={(e) => setNewUser(e.target.value)}
              placeholder={ru ? "Логин (напр. ivan)" : "Username (e.g. ivan)"}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
            />
            <input
              aria-label={ru ? "Отображаемое имя" : "Display name"}
              autoComplete="name"
              value={newUserDisplay}
              onChange={(e) => setNewUserDisplay(e.target.value)}
              placeholder={ru ? "Имя (Иван Петров)" : "Display name"}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
            />
            <input
              aria-label={ru ? "Пароль нового сотрудника" : "New user password"}
              type="password"
              autoComplete="new-password"
              value={newUserPass}
              onChange={(e) => setNewUserPass(e.target.value)}
              placeholder={ru ? "Пароль" : "Password"}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
            />
            <button
              type="submit"
              disabled={creatingUser || !newUser.trim() || newUserPass.length < 4}
              className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-xl bg-[var(--accent)] px-3 py-2 text-xs font-medium text-[var(--on-accent)] disabled:opacity-45"
            >
              <UserPlus className="h-3.5 w-3.5" />
              <span>{ru ? "Добавить" : "Create"}</span>
            </button>
          </form>

          <div className="space-y-1.5">
            {users.map((u) => (
              <div
                key={u.username}
                className="flex items-center justify-between rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
              >
                <div>
                  <span className="font-mono font-semibold text-[var(--text)]">{u.username}</span>{" "}
                  <span className="text-[var(--text-2)]">· {u.display_name}</span>{" "}
                  <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] text-[var(--muted)]">
                    {u.role}
                  </span>
                </div>
                {u.role !== "admin" && (
                  <button
                    type="button"
                    aria-label={ru ? `Удалить аккаунт ${u.username}` : `Delete account ${u.username}`}
                    onClick={async () => {
                      if (typeof window !== "undefined" && !window.confirm(ru ? `Удалить аккаунт «${u.username}»?` : `Delete account "${u.username}"?`)) {
                        return;
                      }
                      try {
                        await api.deleteUser(u.username);
                        toast.success(ru ? "Аккаунт удалён" : "Account removed");
                        await loadUsers();
                      } catch (e) {
                        toast.error(e instanceof Error ? e.message : String(e));
                      }
                    }}
                    className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 text-xs">
        <div className="font-semibold text-[var(--text)]">{ru ? "Язык и Горячие клавиши" : "Language & Shortcuts"}</div>
        <div className="grid max-w-sm grid-cols-2 gap-2">
          <button
            type="button"
            onClick={() => prefs.setPref("lang", "ru")}
            className={`cursor-pointer rounded-xl border py-2 font-medium ${
              prefs.lang === "ru"
                ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
            }`}
          >
            Русский (RU)
          </button>
          <button
            type="button"
            onClick={() => prefs.setPref("lang", "en")}
            className={`cursor-pointer rounded-xl border py-2 font-medium ${
              prefs.lang === "en"
                ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
            }`}
          >
            English (EN)
          </button>
        </div>
        <div className="grid grid-cols-1 gap-1.5 text-[11px] text-[var(--text-2)] sm:grid-cols-2">
          <div><kbd className="rounded border border-[var(--border)] bg-[var(--surface)] px-1 font-mono">Ctrl + Alt + P</kbd>: {ru ? "Открыть Настройки и Студию" : "Open Settings & Studio"}</div>
          <div><kbd className="rounded border border-[var(--border)] bg-[var(--surface)] px-1 font-mono">Ctrl + Alt + L</kbd>: {ru ? "Переключить язык RU / EN" : "Switch language RU / EN"}</div>
          <div><kbd className="rounded border border-[var(--border)] bg-[var(--surface)] px-1 font-mono">Ctrl + Alt + H</kbd>: {ru ? "Дзен-режим" : "Zen mode"}</div>
          <div><kbd className="rounded border border-[var(--border)] bg-[var(--surface)] px-1 font-mono">/</kbd>: {ru ? "Слэш-команды в чате" : "Slash commands"}</div>
        </div>
      </div>
    </div>
  );
}
