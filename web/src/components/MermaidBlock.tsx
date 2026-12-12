"use client";

import React, { useEffect, useId, useState } from "react";
import { Code2, Download, GitBranch } from "lucide-react";
import type { ArtifactItem, UiLang } from "@/lib/types";

export function MermaidBlock({
  code,
  streaming = false,
  lang = "ru",
  onOpenArtifact,
}: {
  code: string;
  streaming?: boolean;
  lang?: UiLang;
  onOpenArtifact?: (art: ArtifactItem) => void;
}) {
  const ru = lang !== "en";
  const uid = useId().replace(/[:]/g, "_");
  const [svg, setSvg] = useState("");
  const [error, setError] = useState("");
  const [showSource, setShowSource] = useState(false);

  useEffect(() => {
    if (streaming || !code.trim()) return;
    let cancelled = false;
    (async () => {
      try {
        const mermaid = (await import("mermaid")).default;
        const isDark = typeof document !== "undefined" && document.documentElement.classList.contains("dark");
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          theme: isDark ? "dark" : "neutral",
          fontFamily: "var(--miyori-font, sans-serif)",
        });
        const out = await mermaid.render(`miyori_mmd_${uid}_${Date.now()}`, code.trim());
        if (!cancelled) {
          setSvg(out.svg);
          setError("");
        }
      } catch (e) {
        if (!cancelled) {
          setSvg("");
          setError(e instanceof Error ? e.message : "Mermaid syntax error");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [code, streaming, uid]);

  const downloadSvg = () => {
    if (!svg) return;
    const blob = new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "miyori-diagram.svg";
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)] shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--surface-2)] px-3.5 py-2 text-xs">
        <div className="flex items-center gap-1.5 font-medium text-[var(--text)]">
          <GitBranch className="h-3.5 w-3.5 text-[var(--accent)]" />
          <span>{ru ? "Диаграмма (Mermaid)" : "Diagram (Mermaid)"}</span>
        </div>
        <div className="flex items-center gap-1.5 text-[11px]">
          <button
            type="button"
            onClick={() => setShowSource((v) => !v)}
            className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[var(--text-2)] hover:border-[var(--accent)]"
          >
            <Code2 className="h-3 w-3" />
            <span>{showSource ? (ru ? "Схема" : "Diagram") : ru ? "Исходник" : "Source"}</span>
          </button>
          {svg && (
            <button
              type="button"
              onClick={downloadSvg}
              className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[var(--text-2)] hover:border-[var(--accent)]"
            >
              <Download className="h-3 w-3" />
              <span>SVG</span>
            </button>
          )}
          {onOpenArtifact && (
            <button
              type="button"
              onClick={() =>
                onOpenArtifact({
                  title: "diagram.mmd",
                  language: "mermaid",
                  content: code,
                })
              }
              className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[var(--text-2)] hover:text-[var(--accent)]"
            >
              <span>{ru ? "В Холст" : "Canvas"}</span>
            </button>
          )}
        </div>
      </div>

      {streaming ? (
        <div className="px-4 py-5 text-xs text-[var(--muted)]">
          {ru ? "Построение диаграммы Mermaid…" : "Rendering Mermaid diagram…"}
        </div>
      ) : showSource || !svg ? (
        <div className="p-3">
          {error && <div className="mb-2 text-[11px] text-[var(--muted)]">{error}</div>}
          <pre className="overflow-x-auto rounded-lg bg-[var(--surface-2)] p-2.5 font-mono text-xs text-[var(--text)]">
            <code>{code}</code>
          </pre>
        </div>
      ) : (
        <div
          className="overflow-x-auto bg-[var(--surface)] p-3 text-center [&>svg]:mx-auto [&>svg]:max-w-full"
          dangerouslySetInnerHTML={{ __html: svg }}
        />
      )}
    </div>
  );
}
