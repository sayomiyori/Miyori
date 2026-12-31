"use client";

import { useEffect, useRef, useState } from "react";

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => prefersReducedMotion());
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setReduced(e.matches);
    setReduced(mq.matches);
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);
  return reduced;
}

/**
 * Adaptive requestAnimationFrame reveal buffer for streaming LLM text.
 * Keeps a single persistent RAF loop running as targetText grows at 60-600 tok/s
 * without self-cancelling on every incoming token, snapping instantly once
 * streaming ends or when reduced motion is requested.
 */
export function useSmoothStream(targetText: string, active: boolean): string {
  const reduced = usePrefersReducedMotion();
  const [shown, setShown] = useState(targetText);
  const shownLenRef = useRef(targetText.length);
  const targetRef = useRef(targetText);
  const activeRef = useRef(active);
  const reducedRef = useRef(reduced);
  const rafRef = useRef<number | null>(null);

  targetRef.current = targetText;
  activeRef.current = active;
  reducedRef.current = reduced;

  // Cancel any pending RAF only on unmount, never on incoming targetText deltas.
  useEffect(() => {
    return () => {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (!active || reduced) {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      shownLenRef.current = targetText.length;
      setShown(targetText);
      return;
    }

    // If a new message or reset shrinks the text, snap down immediately.
    if (targetText.length < shownLenRef.current) {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      shownLenRef.current = targetText.length;
      setShown(targetText);
      return;
    }

    if (shownLenRef.current >= targetText.length) {
      return;
    }

    // Never cancel an already-scheduled RAF loop when new tokens arrive.
    if (rafRef.current !== null) {
      return;
    }

    const tick = () => {
      if (!activeRef.current || reducedRef.current) {
        rafRef.current = null;
        return;
      }
      const target = targetRef.current;
      const cur = shownLenRef.current;
      if (cur >= target.length) {
        rafRef.current = null;
        return;
      }
      const backlog = target.length - cur;
      // Scale catch-up pace with backlog so 600 tok/s streams stay snappy and smooth.
      const step = Math.max(3, Math.ceil(backlog * 0.24));
      let next = Math.min(target.length, cur + step);
      // Avoid slicing UTF-16 surrogate pairs (e.g. emoji) mid-character.
      if (next < target.length) {
        const code = target.charCodeAt(next - 1);
        if (code >= 0xd800 && code <= 0xdbff) {
          next = Math.min(target.length, next + 1);
        }
      }
      shownLenRef.current = next;
      setShown(target.slice(0, next));
      if (next < target.length) {
        rafRef.current = requestAnimationFrame(tick);
      } else {
        rafRef.current = null;
      }
    };

    rafRef.current = requestAnimationFrame(tick);
  }, [targetText, active, reduced]);

  return !active || reduced ? targetText : shown;
}
