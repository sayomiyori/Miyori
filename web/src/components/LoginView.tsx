"use client";

import React, { useState } from "react";
import { Globe, Lock, LogIn } from "lucide-react";
import { dict } from "@/lib/i18n";
import { usePrefsStore } from "@/store/prefs";
import { BrandMark, useBrand } from "./BrandProvider";

interface LoginViewProps {
  onLogin: (username: string, password: string) => Promise<void>;
}

export function LoginView({ onLogin }: LoginViewProps) {
  const prefs = usePrefsStore();
  const brand = useBrand();
  const ru = prefs.lang !== "en";
  const t = dict(prefs.lang);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !password) return;
    setBusy(true);
    setError("");
    try {
      await onLogin(username.trim(), password);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(t.loginError));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-[100dvh] w-full flex-col items-center justify-center bg-[var(--bg)] p-4 text-[var(--text)]">
      <div className="mb-6 flex items-center gap-2.5">
        <BrandMark size="md" />
        <span className="text-xl font-semibold tracking-tight">{brand.brandName}</span>
      </div>

      <form
        onSubmit={submit}
        className="miyori-card w-full max-w-sm space-y-4 border border-[var(--border)] bg-[var(--surface)] p-6 shadow-xl"
      >
        <div className="flex items-start justify-between gap-2">
          <div>
            <h1 className="flex items-center gap-2 text-lg font-semibold text-[var(--text)]">
              <Lock className="h-4 w-4 text-[var(--accent)]" />
              <span>{ru ? `Вход в ${brand.brandName}` : `Sign in to ${brand.brandName}`}</span>
            </h1>
            <p className="mt-1 text-xs leading-relaxed text-[var(--muted)]">{t.loginSubtitle}</p>
          </div>
          <button
            type="button"
            onClick={() => prefs.setPref("lang", prefs.lang === "ru" ? "en" : "ru")}
            className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1 font-mono text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
          >
            <Globe className="h-3 w-3" />
            <span>{prefs.lang.toUpperCase()}</span>
          </button>
        </div>

        <div className="space-y-3">
          <div>
            <label htmlFor="miyori-login-user" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
              {t.loginUsername}
            </label>
            <input
              id="miyori-login-user"
              autoFocus
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder={brand.brandName !== "Miyori Studio" ? (ru ? "логин" : "username") : "miyori"}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="miyori-login-pass" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
              {t.loginPassword}
            </label>
            <input
              id="miyori-login-pass"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
            />
          </div>
        </div>

        {error && (
          <div className="rounded-xl border border-[var(--danger)] bg-[var(--accent-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            {error === "invalid username or password" ? String(t.loginError) : error}
          </div>
        )}

        <button
          type="submit"
          disabled={busy || !username.trim() || !password}
          className="flex w-full cursor-pointer items-center justify-center gap-2 rounded-xl bg-[var(--accent)] py-2.5 text-sm font-medium text-white shadow-sm transition-colors hover:bg-[var(--accent-hover)] disabled:opacity-45"
        >
          <LogIn className="h-4 w-4" />
          <span>{busy ? t.loginSigningIn : t.loginSubmit}</span>
        </button>
      </form>
    </div>
  );
}
