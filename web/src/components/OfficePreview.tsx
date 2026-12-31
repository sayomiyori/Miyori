"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Download, FileArchive, Folder, FileText, Loader2, Search } from "lucide-react";
import { toast } from "sonner";
import { copyText } from "@/lib/clipboard";
import { api } from "@/lib/api";
import type { UiLang } from "@/lib/types";

export interface PptxRun {
  text: string;
  size_pt?: number | null;
  bold?: boolean;
  italic?: boolean;
  color?: string | null;
}

export interface PptxParagraph {
  align?: string;
  bullet?: string;
  runs: PptxRun[];
}

export interface PptxElement {
  type: "line" | "shape" | "image" | "table";
  x: number;
  y: number;
  w: number;
  h: number;
  color?: string;
  width_pt?: number;
  fill?: string | null;
  stroke?: string | null;
  paragraphs?: PptxParagraph[];
  src?: string;
  rows?: string[][];
}

export interface PptxSlide {
  index: number;
  bg: string;
  notes: string;
  elements: PptxElement[];
}

export interface DocxBlock {
  type: "heading" | "paragraph" | "table" | "image";
  level?: number;
  list?: boolean;
  runs?: PptxRun[];
  rows?: string[][];
  src?: string;
}

export interface SpreadsheetSheet {
  name: string;
  rows: string[][];
  total_rows: number;
  truncated: boolean;
}

export interface ArchiveEntry {
  path: string;
  size: number;
  compressed: number;
  is_dir: boolean;
}

export type OfficePreviewPayload =
  | { ok: true; path?: string; kind: "pptx"; slide_w_pt: number; slide_h_pt: number; slides: PptxSlide[] }
  | { ok: true; path?: string; kind: "docx"; blocks: DocxBlock[] }
  | { ok: true; path?: string; kind: "spreadsheet"; sheets: SpreadsheetSheet[] }
  | { ok: true; path?: string; kind: "archive"; entries: ArchiveEntry[]; total: number }
  | { ok: false; path?: string; error: string };

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function alignCss(algn?: string): "left" | "center" | "right" | "justify" {
  if (algn === "ctr") return "center";
  if (algn === "r") return "right";
  if (algn === "just") return "justify";
  return "left";
}

function SlideCanvas({
  slide,
  widthPx,
  heightPx,
}: {
  slide: PptxSlide;
  widthPx: number;
  heightPx: number;
}) {
  return (
    <div
      className="relative overflow-hidden select-text"
      style={{
        width: widthPx,
        height: heightPx,
        backgroundColor: slide.bg || "#FFFFFF",
        color: "#0F172A",
        fontFamily: "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
      }}
    >
      {slide.elements.map((el, idx) => {
        const baseStyle: React.CSSProperties = {
          position: "absolute",
          left: `${el.x}%`,
          top: `${el.y}%`,
          width: `${Math.max(el.w, 0.2)}%`,
          height: el.type === "line" ? undefined : `${Math.max(el.h, 0.2)}%`,
        };
        if (el.type === "line") {
          return (
            <div
              key={idx}
              style={{
                ...baseStyle,
                borderTop: `${el.width_pt || 1}pt solid ${el.color || "#94A3B8"}`,
                height: 0,
              }}
            />
          );
        }
        if (el.type === "image" && el.src) {
          return (
            <img
              key={idx}
              src={el.src}
              alt=""
              style={{ ...baseStyle, objectFit: "contain" }}
              draggable={false}
            />
          );
        }
        if (el.type === "table" && el.rows) {
          return (
            <div key={idx} style={{ ...baseStyle, overflow: "hidden" }}>
              <table className="w-full h-full border-collapse text-[11pt]">
                <tbody>
                  {el.rows.map((row, ri) => (
                    <tr key={ri} className={ri === 0 ? "bg-slate-200/80 font-semibold" : "odd:bg-white/60 even:bg-slate-100/60"}>
                      {row.map((cell, ci) => (
                        <td key={ci} className="border border-slate-300 px-2 py-1 align-top">
                          {cell}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        return (
          <div
            key={idx}
            style={{
              ...baseStyle,
              backgroundColor: el.fill || "transparent",
              border: el.stroke ? `1pt solid ${el.stroke}` : undefined,
              padding: "4pt 6pt",
              boxSizing: "border-box",
              overflow: "hidden",
              display: "flex",
              flexDirection: "column",
              justifyContent: "flex-start",
              gap: "4pt",
            }}
          >
            {(el.paragraphs || []).map((p, pi) => (
              <p
                key={pi}
                style={{
                  margin: 0,
                  textAlign: alignCss(p.align),
                  lineHeight: 1.3,
                  whiteSpace: "pre-wrap",
                  wordBreak: "break-word",
                }}
              >
                {p.bullet ? <span style={{ marginRight: "6pt" }}>{p.bullet}</span> : null}
                {p.runs.map((r, ri) => (
                  <span
                    key={ri}
                    style={{
                      fontSize: r.size_pt ? `${r.size_pt}pt` : "16pt",
                      fontWeight: r.bold ? 700 : 400,
                      fontStyle: r.italic ? "italic" : "normal",
                      color: r.color || "#0F172A",
                    }}
                  >
                    {r.text}
                  </span>
                ))}
              </p>
            ))}
          </div>
        );
      })}
    </div>
  );
}

function PptxViewer({ data, ru }: { data: Extract<OfficePreviewPayload, { kind: "pptx" }>; ru: boolean }) {
  const [idx, setIdx] = useState(0);
  const stageRef = useRef<HTMLDivElement>(null);
  const [stageWidth, setStageWidth] = useState(640);

  const slideCount = data.slides.length;
  const safeIdx = Math.min(idx, Math.max(0, slideCount - 1));
  const activeSlide = data.slides[safeIdx];
  const virtualW = (data.slide_w_pt || 960) * (96 / 72);
  const virtualH = (data.slide_h_pt || 540) * (96 / 72);
  const scale = Math.max(0.15, Math.min(1.5, (stageWidth - 24) / virtualW));
  const scaledW = Math.round(virtualW * scale);
  const scaledH = Math.round(virtualH * scale);

  useEffect(() => {
    setIdx(0);
  }, [data.slides]);

  useEffect(() => {
    const el = stageRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        if (entry.contentRect.width > 0) setStageWidth(entry.contentRect.width);
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const viewerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      if (!viewerRef.current || viewerRef.current.getClientRects().length === 0) return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) return;
      const activeEl = document.activeElement as HTMLElement | null;
      const insideViewer = Boolean(viewerRef.current && activeEl && viewerRef.current.contains(activeEl));
      const modalOpen = Boolean(document.querySelector('[role="dialog"][aria-modal="true"]'));
      if (!insideViewer && (modalOpen || (activeEl && activeEl !== document.body))) return;
      if (e.key === "ArrowLeft") setIdx((i) => Math.max(0, Math.min(i, slideCount - 1) - 1));
      if (e.key === "ArrowRight") setIdx((i) => Math.min(slideCount - 1, Math.min(i, slideCount - 1) + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [slideCount]);

  if (!activeSlide) {
    return <div className="p-6 text-center text-xs text-[var(--muted)]">{ru ? "Презентация пуста" : "Presentation is empty"}</div>;
  }

  return (
    <div ref={viewerRef} tabIndex={-1} className="flex flex-col h-full min-h-0 bg-[var(--bg)]">
      <div className="flex items-center justify-between gap-2 px-3 py-2 border-b border-[var(--border)] bg-[var(--surface-2)]/60">
        <span className="text-xs font-medium text-[var(--muted)]">
          {ru ? `Слайд ${safeIdx + 1} из ${slideCount}` : `Slide ${safeIdx + 1} of ${slideCount}`}
        </span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={safeIdx === 0}
            onClick={() => setIdx((i) => Math.max(0, Math.min(i, slideCount - 1) - 1))}
            aria-label={ru ? "Предыдущий слайд" : "Previous slide"}
            className="inline-flex cursor-pointer items-center justify-center w-7 h-7 rounded-md border border-[var(--border)] bg-[var(--surface)] text-[var(--text)] disabled:opacity-40 hover:border-[var(--accent)]"
            title={ru ? "Предыдущий слайд" : "Previous slide"}
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <button
            type="button"
            disabled={safeIdx >= slideCount - 1}
            onClick={() => setIdx((i) => Math.min(slideCount - 1, Math.min(i, slideCount - 1) + 1))}
            aria-label={ru ? "Следующий слайд" : "Next slide"}
            className="inline-flex cursor-pointer items-center justify-center w-7 h-7 rounded-md border border-[var(--border)] bg-[var(--surface)] text-[var(--text)] disabled:opacity-40 hover:border-[var(--accent)]"
            title={ru ? "Следующий слайд" : "Next slide"}
          >
            <ChevronRight className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div ref={stageRef} className="flex-1 min-h-0 overflow-auto p-3 flex flex-col items-center gap-3">
        <div
          className="relative rounded-lg overflow-hidden shadow-lg ring-1 ring-black/15 shrink-0"
          style={{ width: scaledW, height: scaledH }}
        >
          <div style={{ width: virtualW, height: virtualH, transform: `scale(${scale})`, transformOrigin: "top left" }}>
            <SlideCanvas slide={activeSlide} widthPx={virtualW} heightPx={virtualH} />
          </div>
        </div>

        {activeSlide.notes ? (
          <div className="w-full max-w-3xl rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--muted)]">
            <div className="font-medium text-[var(--text)] mb-1">{ru ? "Заметки к слайду" : "Speaker notes"}</div>
            <p className="whitespace-pre-wrap">{activeSlide.notes}</p>
          </div>
        ) : null}
      </div>

      {slideCount > 1 ? (
        <div className="flex items-center gap-2 px-3 py-2 border-t border-[var(--border)] overflow-x-auto bg-[var(--surface-2)]/40 shrink-0">
          {data.slides.map((s, sIdx) => {
            const thumbW = 112;
            const thumbScale = thumbW / virtualW;
            const thumbH = Math.round(virtualH * thumbScale);
            const active = sIdx === safeIdx;
            return (
              <button
                key={s.index}
                type="button"
                aria-label={ru ? `Слайд ${s.index}` : `Slide ${s.index}`}
                aria-current={active ? "true" : undefined}
                onClick={() => setIdx(sIdx)}
                className={`relative shrink-0 rounded overflow-hidden border transition-opacity duration-150 ${
                  active
                    ? "border-[var(--accent)] ring-2 ring-[var(--accent)]/40"
                    : "border-[var(--border)] opacity-75 hover:opacity-100"
                }`}
                style={{ width: thumbW, height: thumbH }}
                title={ru ? `Слайд ${s.index}` : `Slide ${s.index}`}
              >
                <div style={{ width: virtualW, height: virtualH, transform: `scale(${thumbScale})`, transformOrigin: "top left", pointerEvents: "none" }}>
                  <SlideCanvas slide={s} widthPx={virtualW} heightPx={virtualH} />
                </div>
                <span className="absolute bottom-0.5 right-1 rounded bg-black/60 px-1 text-[10px] text-white">
                  {s.index}
                </span>
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

function DocxViewer({ data, ru }: { data: Extract<OfficePreviewPayload, { kind: "docx" }>; ru: boolean }) {
  if (!data.blocks.length) {
    return <div className="p-6 text-center text-xs text-[var(--muted)]">{ru ? "Документ пуст" : "Document is empty"}</div>;
  }
  return (
    <div className="h-full overflow-auto p-4 bg-[var(--bg)]">
      <div className="max-w-3xl mx-auto rounded-xl bg-white text-slate-900 shadow-sm ring-1 ring-black/10 p-6 space-y-3">
        {data.blocks.map((b, idx) => {
          if (b.type === "image" && b.src) {
            return <img key={idx} src={b.src} alt="" className="max-w-full rounded-md my-2" />;
          }
          if (b.type === "table" && b.rows) {
            return (
              <div key={idx} className="overflow-x-auto my-3">
                <table className="w-full border-collapse text-xs">
                  <tbody>
                    {b.rows.map((row, ri) => (
                      <tr key={ri} className={ri === 0 ? "bg-slate-100 font-semibold" : "odd:bg-white even:bg-slate-50"}>
                        {row.map((cell, ci) => (
                          <td key={ci} className="border border-slate-300 px-2.5 py-1.5 align-top whitespace-pre-wrap">
                            {cell}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          }
          const content = (b.runs || []).map((r, ri) => (
            <span
              key={ri}
              style={{
                fontWeight: r.bold ? 700 : undefined,
                fontStyle: r.italic ? "italic" : undefined,
                color: r.color || undefined,
              }}
            >
              {r.text}
            </span>
          ));
          if (b.type === "heading") {
            const cls =
              b.level === 1
                ? "text-xl font-bold mt-2"
                : b.level === 2
                  ? "text-lg font-semibold mt-2"
                  : "text-base font-semibold mt-1";
            if (b.level === 1) return <h2 key={idx} className={cls}>{content}</h2>;
            if (b.level === 2) return <h3 key={idx} className={cls}>{content}</h3>;
            return <h4 key={idx} className={cls}>{content}</h4>;
          }
          return (
            <p key={idx} className="text-sm leading-relaxed whitespace-pre-wrap">
              {b.list ? <span className="mr-2">•</span> : null}
              {content}
            </p>
          );
        })}
      </div>
    </div>
  );
}

function SpreadsheetViewer({ data, ru }: { data: Extract<OfficePreviewPayload, { kind: "spreadsheet" }>; ru: boolean }) {
  const [sheetIdx, setSheetIdx] = useState(0);
  const [query, setQuery] = useState("");
  const [activeCell, setActiveCell] = useState<{ r: number; c: number }>({ r: 0, c: 0 });
  const cellRefs = useRef<Map<string, HTMLTableCellElement>>(new Map());
  const activeSheet = data.sheets[Math.min(sheetIdx, Math.max(0, data.sheets.length - 1))];

  useEffect(() => {
    setSheetIdx(0);
    setQuery("");
    setActiveCell({ r: 0, c: 0 });
  }, [data.sheets]);

  const filteredRows = useMemo(() => {
    if (!activeSheet) return [];
    const q = query.trim().toLowerCase();
    if (!q) return activeSheet.rows;
    return activeSheet.rows.filter((row, idx) => idx === 0 || row.some((c) => c.toLowerCase().includes(q)));
  }, [activeSheet, query]);

  const safeActiveCell = useMemo(() => {
    if (filteredRows.length === 0) return { r: -1, c: -1 };
    let r = Math.max(0, Math.min(filteredRows.length - 1, activeCell.r));
    if (!filteredRows[r] || filteredRows[r].length === 0) {
      r = filteredRows.findIndex((row) => row.length > 0);
      if (r === -1) return { r: -1, c: -1 };
    }
    const c = Math.max(0, Math.min(filteredRows[r].length - 1, activeCell.c));
    return { r, c };
  }, [filteredRows, activeCell]);

  const focusCell = (r: number, c: number) => {
    if (filteredRows.length === 0) return;
    const clampedR = Math.max(0, Math.min(filteredRows.length - 1, r));
    const rowLen = filteredRows[clampedR]?.length || 0;
    if (rowLen === 0) return;
    const clampedC = Math.max(0, Math.min(rowLen - 1, c));
    setActiveCell({ r: clampedR, c: clampedC });
    cellRefs.current.get(`${clampedR}:${clampedC}`)?.focus();
  };

  const copyCell = async (cell: string) => {
    const ok = await copyText(cell);
    if (ok) toast.success(ru ? "Ячейка скопирована" : "Cell copied");
    else toast.error(ru ? "Не удалось скопировать" : "Copy failed");
  };

  if (!activeSheet) {
    return <div className="p-6 text-center text-xs text-[var(--muted)]">{ru ? "Таблица пуста" : "Spreadsheet is empty"}</div>;
  }

  return (
    <div className="flex flex-col h-full min-h-0">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 border-b border-[var(--border)] bg-[var(--surface-2)]/60">
        <div className="flex items-center gap-1 flex-wrap">
          {data.sheets.map((sh, i) => (
            <button
              key={sh.name}
              type="button"
              aria-pressed={i === sheetIdx}
              onClick={() => {
                setSheetIdx(i);
                setActiveCell({ r: 0, c: 0 });
              }}
              className={`cursor-pointer px-2.5 py-1 rounded-md text-xs border ${
                i === sheetIdx
                  ? "bg-[var(--accent)]/15 border-[var(--accent)] text-[var(--text)] font-medium"
                  : "border-[var(--border)] text-[var(--muted)] hover:text-[var(--text)]"
              }`}
            >
              {sh.name}
            </button>
          ))}
        </div>
        <div className="relative min-w-0 flex-1 sm:flex-none">
          <Search className="w-3.5 h-3.5 absolute left-2 top-1/2 -translate-y-1/2 text-[var(--muted)]" />
          <input
            aria-label={ru ? "Фильтр строк таблицы" : "Filter spreadsheet rows"}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveCell({ r: 0, c: 0 });
            }}
            placeholder={ru ? "Фильтр строк…" : "Filter rows…"}
            className="w-full pl-7 pr-2.5 py-1 rounded-md text-xs bg-[var(--surface)] border border-[var(--border)] text-[var(--text)] outline-none focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] sm:w-44"
          />
        </div>
      </div>

      {activeSheet.truncated ? (
        <div className="px-3 py-1.5 text-[11px] font-medium text-[var(--warn)] bg-[var(--surface-2)] border-b border-[var(--border)]">
          {ru
            ? `Показаны первые ${activeSheet.rows.length} из ${activeSheet.total_rows} строк.`
            : `Showing first ${activeSheet.rows.length} of ${activeSheet.total_rows} rows.`}
        </div>
      ) : null}

      <div className="flex-1 min-h-0 overflow-auto">
        <table role="grid" className="w-full border-collapse text-xs">
          <tbody>
            {filteredRows.map((row, ri) => (
              <tr key={ri} className={ri === 0 ? "sticky top-0 bg-[var(--surface-2)] font-semibold z-10" : "odd:bg-[var(--surface)] even:bg-[var(--surface-2)]/30"}>
                <th scope="row" className="border-b border-r border-[var(--border)] px-2 py-1 text-[10px] font-normal text-[var(--muted)] select-none w-9 text-right">
                  {ri + 1}
                </th>
                {row.map((cell, ci) => {
                  const isActive = safeActiveCell.r === ri && safeActiveCell.c === ci;
                  const CellTag = ri === 0 ? "th" : "td";
                  return (
                    <CellTag
                      key={ci}
                      scope={ri === 0 ? "col" : undefined}
                      ref={(el: HTMLTableCellElement | null) => {
                        const k = `${ri}:${ci}`;
                        if (el) cellRefs.current.set(k, el);
                        else cellRefs.current.delete(k);
                      }}
                      tabIndex={isActive ? 0 : -1}
                      onFocus={() => setActiveCell({ r: ri, c: ci })}
                      onClick={() => {
                        setActiveCell({ r: ri, c: ci });
                        void copyCell(cell);
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "ArrowRight") {
                          e.preventDefault();
                          focusCell(ri, ci + 1);
                        } else if (e.key === "ArrowLeft") {
                          e.preventDefault();
                          focusCell(ri, ci - 1);
                        } else if (e.key === "ArrowDown") {
                          e.preventDefault();
                          focusCell(ri + 1, ci);
                        } else if (e.key === "ArrowUp") {
                          e.preventDefault();
                          focusCell(ri - 1, ci);
                        } else if (e.key === "Enter" || e.key === " " || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "c")) {
                          e.preventDefault();
                          void copyCell(cell);
                        }
                      }}
                      title={
                        cell
                          ? `${cell} — ${ru ? "нажмите, Enter или Ctrl+C для копирования" : "click, Enter or Ctrl+C to copy"}`
                          : ru
                            ? "Нажмите, Enter или Ctrl+C для копирования; стрелки для навигации"
                            : "Click, Enter or Ctrl+C to copy; arrows to navigate"
                      }
                      className="border-b border-r border-[var(--border)] px-2.5 py-1.5 text-left max-w-[260px] truncate cursor-pointer hover:bg-[var(--accent)]/10 focus-visible:bg-[var(--accent)]/15 focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
                    >
                      {cell}
                    </CellTag>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ArchiveViewer({ data, ru }: { data: Extract<OfficePreviewPayload, { kind: "archive" }>; ru: boolean }) {
  const [query, setQuery] = useState("");
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return data.entries;
    return data.entries.filter((e) => e.path.toLowerCase().includes(q));
  }, [data.entries, query]);

  return (
    <div className="flex flex-col h-full min-h-0">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 border-b border-[var(--border)] bg-[var(--surface-2)]/60">
        <span className="inline-flex items-center gap-1.5 text-xs text-[var(--muted)]">
          <FileArchive className="w-3.5 h-3.5" />
          {ru ? `Файлов в архиве: ${data.total}` : `Files in archive: ${data.total}`}
        </span>
        <div className="relative min-w-0 flex-1 sm:flex-none">
          <Search className="w-3.5 h-3.5 absolute left-2 top-1/2 -translate-y-1/2 text-[var(--muted)]" />
          <input
            aria-label={ru ? "Поиск в архиве" : "Search archive"}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={ru ? "Поиск в архиве…" : "Search archive…"}
            className="w-full pl-7 pr-2.5 py-1 rounded-md text-xs bg-[var(--surface)] border border-[var(--border)] text-[var(--text)] outline-none focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] sm:w-44"
          />
        </div>
      </div>
      <div className="flex-1 min-h-0 overflow-auto divide-y divide-[var(--border)]">
        {filtered.map((entry) => (
          <div key={entry.path} className="flex items-center justify-between gap-3 px-3 py-2 text-xs">
            <span className="inline-flex items-center gap-2 min-w-0">
              {entry.is_dir ? <Folder className="w-3.5 h-3.5 text-[var(--warn)] shrink-0" /> : <FileText className="w-3.5 h-3.5 text-[var(--muted)] shrink-0" />}
              <span className="truncate font-mono">{entry.path}</span>
            </span>
            <span className="shrink-0 text-[11px] text-[var(--muted)] tabular-nums">
              {entry.is_dir ? (ru ? "папка" : "folder") : formatBytes(entry.size)}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function OfficePreview({
  path,
  projectId,
  lang = "ru",
  onDownload,
}: {
  path: string;
  projectId?: string;
  lang?: UiLang;
  onDownload?: () => void;
}) {
  const ru = lang !== "en";
  const [data, setData] = useState<OfficePreviewPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [retryTick, setRetryTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setData(null);
    api
      .getOfficePreview(path, projectId)
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((err) => {
        if (!cancelled) setData({ ok: false, error: err instanceof Error ? err.message : String(err) });
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [path, projectId, retryTick]);

  if (loading) {
    return (
      <div className="flex-1 h-full flex flex-col items-center justify-center gap-2 text-xs text-[var(--muted)]">
        <Loader2 className="w-5 h-5 animate-spin text-[var(--accent)]" />
        <span>{ru ? "Подготовка предпросмотра…" : "Preparing preview…"}</span>
      </div>
    );
  }

  if (!data || !data.ok) {
    return (
      <div className="flex-1 h-full flex flex-col items-center justify-center gap-3 p-6 text-center">
        <p className="text-sm font-medium text-[var(--text)]">{ru ? "Не удалось построить предпросмотр" : "Preview unavailable"}</p>
        <p className="text-xs text-[var(--muted)] max-w-md">{data?.error || (ru ? "Неизвестная ошибка" : "Unknown error")}</p>
        <div className="flex flex-wrap items-center justify-center gap-2">
          <button
            type="button"
            onClick={() => setRetryTick((n) => n + 1)}
            className="inline-flex min-h-6 cursor-pointer items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] text-[var(--text)] text-xs font-medium hover:border-[var(--accent)]"
          >
            {ru ? "Повторить" : "Retry"}
          </button>
          {onDownload ? (
            <button
              type="button"
              onClick={onDownload}
              className="inline-flex min-h-6 cursor-pointer items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[var(--accent)] text-[var(--on-accent)] text-xs font-medium"
            >
              <Download className="w-3.5 h-3.5" />
              {ru ? "Скачать файл" : "Download file"}
            </button>
          ) : null}
        </div>
      </div>
    );
  }

  if (data.kind === "pptx") return <PptxViewer data={data} ru={ru} />;
  if (data.kind === "docx") return <DocxViewer data={data} ru={ru} />;
  if (data.kind === "spreadsheet") return <SpreadsheetViewer data={data} ru={ru} />;
  return <ArchiveViewer data={data} ru={ru} />;
}
