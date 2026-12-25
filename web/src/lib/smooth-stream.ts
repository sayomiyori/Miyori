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
 * Smooths bursty speculative-decoding chunks into a steady 60fps flow while
 * snapping instantly once streaming ends or when reduced motion is requested.
 */
export function useSmoothStream(targetText: string, active: boolean): string {
  const reduced = usePrefersReducedMotion();
  const [shown, setShown] = useState(targetText);
  const shownLenRef = useRef(targetText.length);
  const targetRef = useRef(targetText);
  const rafRef = useRef<number | null>(null);

  targetRef.current = targetText;

  useEffect(() => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }

    if (!active || reduced) {
      shownLenRef.current = targetText.length;
      setShown(targetText);
      return;
    }

    // If a new message or reset shrinks the text, snap down immediately.
    if (targetText.length < shownLenRef.current) {
      shownLenRef.current = targetText.length;
      setShown(targetText);
      return;
    }

    if (shownLenRef.current >= targetText.length) {
      return;
    }

    const tick = () => {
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

    return () => {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [targetText, active, reduced]);

  return !active || reduced ? targetText : shown;
}
