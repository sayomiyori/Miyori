"use client";

import React, { useEffect, useState } from "react";
import { Code2, Download, GitBranch } from "lucide-react";
import type { ArtifactItem, UiLang } from "@/lib/types";

const MERMAID_SVG_CACHE = new Map<string, string>();
let mermaidSeq = 1;

function isDomDark(): boolean {
  return typeof document !== "undefined" && document.documentElement.classList.contains("dark");
}

export const MermaidBlock = React.memo(function MermaidBlock({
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
  const trimmed = code.trim();
  const [darkMode, setDarkMode] = useState<boolean>(() => isDomDark());
  const cacheKey = `${darkMode ? "d" : "l"}:${trimmed}`;
  const [svg, setSvg] = useState<string>(() => MERMAID_SVG_CACHE.get(cacheKey) || "");
  const [error, setError] = useState("");
  const [showSource, setShowSource] = useState(false);

  // Watch html.dark transitions so Mermaid re-renders cleanly on theme switch
  useEffect(() => {
    if (typeof document === "undefined") return;
    const obs = new MutationObserver(() => {
      setDarkMode(isDomDark());
    });
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => obs.disconnect();
  }, []);

  useEffect(() => {
    if (streaming) return;
    if (!trimmed) {
      setSvg("");
      setError("");
      return;
    }
    const cached = MERMAID_SVG_CACHE.get(cacheKey);
    if (cached) {
      setSvg(cached);
      setError("");
      return;
    }
    let cancelled = false;
    let renderId = "";
    setSvg("");
    setError("");
    (async () => {
      try {
        const mermaid = (await import("mermaid")).default;
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          suppressErrorRendering: true,
          theme: darkMode ? "dark" : "neutral",
          fontFamily: "IBM Plex Sans, Inter, sans-serif",
        });
        renderId = `miyori_mmd_${mermaidSeq++}`;
        const out = await mermaid.render(renderId, trimmed);
        if (!cancelled && out?.svg) {
          if (MERMAID_SVG_CACHE.size > 40) MERMAID_SVG_CACHE.clear();
          MERMAID_SVG_CACHE.set(cacheKey, out.svg);
          setSvg(out.svg);
          setError("");
        }
      } catch (e) {
        if (renderId && typeof document !== "undefined") {
          document.getElementById(`d${renderId}`)?.remove();
          document.getElementById(renderId)?.remove();
        }
        if (!cancelled) {
          setSvg("");
          setError(e instanceof Error ? e.message : "Mermaid syntax error");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [trimmed, streaming, darkMode, cacheKey]);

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
});
