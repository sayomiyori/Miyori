"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Check, ShieldAlert, Square, X } from "lucide-react";
import { api } from "@/lib/api";
import { useFocusTrap } from "@/lib/use-focus-trap";
import type { PendingApproval, UiLang } from "@/lib/types";

interface ApprovalDialogProps {
  approvals: PendingApproval[];
  lang: UiLang;
  onResolved: (approvalId: string) => void;
  onCancelTurn?: () => void;
}

export function ApprovalDialog({ approvals, lang, onResolved, onCancelTurn }: ApprovalDialogProps) {
  const item = approvals[0];
  const [submitting, setSubmitting] = useState(false);
  const [reason, setReason] = useState("");
  const [errMsg, setErrMsg] = useState("");
  const [nowS, setNowS] = useState(() => Date.now() / 1000);

  const inFlightIdRef = useRef<string | null>(null);
  const activeIdRef = useRef<string | undefined>(item?.id);
  const approveBtnRef = useRef<HTMLButtonElement | null>(null);
  const denyBtnRef = useRef<HTMLButtonElement | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  activeIdRef.current = item?.id;
  useFocusTrap(dialogRef, Boolean(item));

  const ru = lang !== "en";

  useEffect(() => {
    if (!item) {
      inFlightIdRef.current = null;
      return;
    }
    inFlightIdRef.current = null;
    setSubmitting(false);
    setReason("");
    setErrMsg("");
    setNowS(Date.now() / 1000);
    const id = window.setInterval(() => setNowS(Date.now() / 1000), 1000);
    const preferDeny = item.risk === "dangerous" || Boolean(item.args_truncated);
    const focusTimer = window.setTimeout(
      () => (preferDeny ? denyBtnRef.current : approveBtnRef.current)?.focus(),
      0,
    );
    return () => {
      window.clearInterval(id);
      window.clearTimeout(focusTimer);
    };
  }, [item?.id]);

  const handleDecisionRef = useRef<(decision: "approve" | "deny") => Promise<void>>(async () => {});

  const hasActiveItem = Boolean(item);

  useEffect(() => {
    if (!hasActiveItem) return;
    const onCaptureKey = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        void handleDecisionRef.current("deny");
      }
    };
    window.addEventListener("keydown", onCaptureKey, true);
    return () => window.removeEventListener("keydown", onCaptureKey, true);
  }, [hasActiveItem]);

  if (!item) return null;

  const remainingS = Math.max(0, Math.ceil(item.expires - nowS));
  const isExpired = remainingS <= 0;
  const isDangerous = item.risk === "dangerous";

  const handleDecision = async (decision: "approve" | "deny") => {
    const targetId = item.id;
    if (inFlightIdRef.current === targetId) return;
    inFlightIdRef.current = targetId;
    setSubmitting(true);
    setErrMsg("");
    try {
      await api.resolveApproval(targetId, decision, decision === "deny" ? reason.trim() : "");
      if (activeIdRef.current === targetId) {
        onResolved(targetId);
      }
    } catch (err) {
      if (activeIdRef.current !== targetId) return;
      const status = (err as { status?: number } | null)?.status;
      const msg = err instanceof Error ? err.message : "Failed";
      if (
        status === 404 ||
        status === 409 ||
        msg.toLowerCase().includes("not found") ||
        msg.toLowerCase().includes("already resolved")
      ) {
        onResolved(targetId);
      } else {
        setErrMsg(msg);
      }
    } finally {
      if (inFlightIdRef.current === targetId) {
        inFlightIdRef.current = null;
      }
      if (activeIdRef.current === targetId) {
        setSubmitting(false);
      }
    }
  };
  handleDecisionRef.current = handleDecision;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="approval-dialog-title"
    >
      <div ref={dialogRef} className="w-full max-w-lg rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-2xl space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div
              className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border ${
                isDangerous
                  ? "border-[var(--danger)]/40 bg-[var(--danger)]/10 text-[var(--danger)]"
                  : "border-[var(--warn)]/40 bg-[var(--warn)]/15 text-[var(--warn)]"
              }`}
            >
              {isDangerous ? <ShieldAlert className="h-5 w-5" /> : <AlertTriangle className="h-5 w-5" />}
            </div>
            <div>
              <h2 id="approval-dialog-title" className="text-sm font-semibold text-[var(--text)]">
                {ru ? "Подтверждение вызова инструмента" : "Tool Approval Required"}
              </h2>
              <p className="text-xs text-[var(--muted)]">
                {ru ? "Агент ждёт разрешения перед выполнением" : "Agent paused until you allow or deny"}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-1.5 text-[11px] font-mono">
            {approvals.length > 1 && (
              <span className="rounded-full border border-[var(--border)] px-2 py-0.5 text-[var(--muted)]">
                +{approvals.length - 1}
              </span>
            )}
            <span
              className={`rounded-full border px-2 py-0.5 tabular-nums ${
                isExpired
                  ? "border-[var(--danger)]/40 bg-[var(--accent-soft)] text-[var(--danger)]"
                  : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)]"
              }`}
            >
              {isExpired ? (ru ? "истёк" : "expired") : `${remainingS}s`}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="font-mono font-semibold text-[var(--text)]">{item.tool}</span>
          <span
            className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${
              isDangerous
                ? "border-[var(--danger)]/40 bg-[var(--danger)]/10 text-[var(--danger)]"
                : "border-[var(--warn)]/40 bg-[var(--warn)]/10 text-[var(--warn)]"
            }`}
          >
            {item.risk}
          </span>
        </div>

        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-medium text-[var(--muted)]">
            <span>{ru ? "Аргументы (секреты скрыты):" : "Arguments (secrets redacted):"}</span>
            {item.args_sha256 && (
              <span className="font-mono text-[10px] text-[var(--muted)]" title={item.args_sha256}>
                SHA-256: {item.args_sha256.slice(0, 16)}
              </span>
            )}
          </div>
          {item.args_truncated && (
            <div
              role="alert"
              className="rounded-lg border border-[var(--warn)]/40 bg-[var(--warn)]/10 px-2.5 py-1.5 text-[11px] text-[var(--warn)]"
            >
              {ru
                ? "Внимание: аргументы длинные или частично усечены. Прокрутите блок до конца перед подтверждением."
                : "Warning: arguments are long or partially truncated. Scroll to inspect the full payload before approving."}
            </div>
          )}
          <pre className="max-h-60 overflow-auto rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 font-mono text-xs text-[var(--text-2)] whitespace-pre-wrap break-all">
            {item.args_full || item.args_preview || "{}"}
          </pre>
        </div>

        <input
          type="text"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          aria-label={ru ? "Причина отказа" : "Optional denial reason"}
          placeholder={ru ? "Причина отказа (необязательно)" : "Optional denial reason"}
          className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text)] outline-none focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          disabled={submitting}
        />

        {errMsg && (
          <div role="alert" className="rounded-lg border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--danger)]">
            {errMsg}
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          {onCancelTurn ? (
            <button
              type="button"
              disabled={submitting}
              onClick={onCancelTurn}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-transparent px-3 py-2 text-xs font-medium text-[var(--muted)] hover:border-[var(--danger)]/50 hover:text-[var(--danger)] disabled:opacity-50"
            >
              <Square className="h-3 w-3" />
              <span>{ru ? "Остановить ход" : "Stop Turn"}</span>
            </button>
          ) : (
            <span />
          )}
          <div className="flex items-center gap-2">
            <button
              ref={denyBtnRef}
              type="button"
              disabled={submitting}
              onClick={() => void handleDecision("deny")}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3.5 py-2 text-xs font-medium text-[var(--text)] hover:border-[var(--danger)]/50 hover:text-[var(--danger)] disabled:opacity-50"
            >
              <X className="h-3.5 w-3.5" />
              <span>{ru ? "Отклонить" : "Deny"}</span>
            </button>
            <button
              ref={approveBtnRef}
              type="button"
              disabled={submitting || isExpired}
              onClick={() => void handleDecision("approve")}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-semibold text-[var(--on-accent)] hover:opacity-90 disabled:opacity-50"
            >
              <Check className="h-3.5 w-3.5" />
              <span>{ru ? "Разрешить" : "Approve"}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
