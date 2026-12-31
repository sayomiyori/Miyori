"use client";

import React, { useEffect, useRef, useState } from "react";
import { Check, Crosshair, EyeOff, Pencil, RotateCcw, Square, X } from "lucide-react";
import { toast } from "sonner";
import { useFocusTrap } from "@/lib/use-focus-trap";
import type { UiLang } from "@/lib/types";

interface ImageAnnotatorModalProps {
  open: boolean;
  src: string;
  lang: UiLang;
  onClose: () => void;
  onSave: (annotatedDataUrl: string) => void;
}

type ToolKind = "arrow" | "rect" | "pen" | "redact";

const MAX_CANVAS_EDGE = 2048;
const MAX_UNDO_SNAPSHOTS = 8;

export function ImageAnnotatorModal({ open, src, lang, onClose, onSave }: ImageAnnotatorModalProps) {
  const ru = lang !== "en";
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  useFocusTrap(dialogRef, open);
  const [tool, setTool] = useState<ToolKind>("arrow");
  const [color, setColor] = useState("#dc2626");
  const [history, setHistory] = useState<ImageData[]>([]);
  const drawingRef = useRef<{ active: boolean; x0: number; y0: number; snap: ImageData | null }>({
    active: false,
    x0: 0,
    y0: 0,
    snap: null,
  });

  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const ruRef = useRef(ru);
  ruRef.current = ru;

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      if (e.key === "Escape") {
        e.preventDefault();
        onCloseRef.current();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  useEffect(() => {
    if (!open || !src) return;
    let cancelled = false;
    setHistory([]);
    drawingRef.current = { active: false, x0: 0, y0: 0, snap: null };
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      if (cancelled) return;
      const cvs = canvasRef.current;
      if (!cvs) return;
      const natW = img.naturalWidth || 800;
      const natH = img.naturalHeight || 600;
      const scale = Math.min(1, MAX_CANVAS_EDGE / Math.max(natW, natH));
      cvs.width = Math.max(1, Math.round(natW * scale));
      cvs.height = Math.max(1, Math.round(natH * scale));
      const ctx = cvs.getContext("2d");
      if (!ctx) return;
      ctx.drawImage(img, 0, 0, cvs.width, cvs.height);
      setHistory([ctx.getImageData(0, 0, cvs.width, cvs.height)]);
    };
    img.onerror = () => {
      if (cancelled) return;
      toast.error(ruRef.current ? "Не удалось загрузить изображение для разметки" : "Failed to load image for annotation");
      onCloseRef.current();
    };
    img.src = src;
    return () => {
      cancelled = true;
      drawingRef.current.snap = null;
    };
  }, [open, src]);

  if (!open) return null;

  const coords = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const cvs = canvasRef.current!;
    const rect = cvs.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / Math.max(rect.width, 1)) * cvs.width,
      y: ((e.clientY - rect.top) / Math.max(rect.height, 1)) * cvs.height,
    };
  };

  const drawArrow = (ctx: CanvasRenderingContext2D, x1: number, y1: number, x2: number, y2: number, strokeW: number) => {
    const head = strokeW * 3.5;
    const angle = Math.atan2(y2 - y1, x2 - x1);
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - head * Math.cos(angle - Math.PI / 6), y2 - head * Math.sin(angle - Math.PI / 6));
    ctx.lineTo(x2 - head * Math.cos(angle + Math.PI / 6), y2 - head * Math.sin(angle + Math.PI / 6));
    ctx.closePath();
    ctx.fill();
  };

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const cvs = canvasRef.current;
    const ctx = cvs?.getContext("2d");
    if (!cvs || !ctx) return;
    cvs.setPointerCapture?.(e.pointerId);
    const { x, y } = coords(e);
    const snap = ctx.getImageData(0, 0, cvs.width, cvs.height);
    drawingRef.current = { active: true, x0: x, y0: y, snap };
    if (tool === "pen") {
      ctx.strokeStyle = color;
      ctx.lineWidth = Math.max(3, cvs.width / 180);
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(x, y);
    }
  };

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!drawingRef.current.active) return;
    const cvs = canvasRef.current;
    const ctx = cvs?.getContext("2d");
    if (!cvs || !ctx) return;
    const { x, y } = coords(e);
    const strokeW = Math.max(3, cvs.width / 180);

    if (tool === "pen") {
      ctx.lineTo(x, y);
      ctx.stroke();
      return;
    }
    if (drawingRef.current.snap) {
      ctx.putImageData(drawingRef.current.snap, 0, 0);
    }
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = strokeW;
    const { x0, y0 } = drawingRef.current;
    if (tool === "rect") {
      ctx.strokeRect(x0, y0, x - x0, y - y0);
    } else if (tool === "redact") {
      ctx.fillStyle = "#111111";
      ctx.fillRect(x0, y0, x - x0, y - y0);
    } else if (tool === "arrow") {
      drawArrow(ctx, x0, y0, x, y, strokeW);
    }
  };

  const onPointerUp = () => {
    if (!drawingRef.current.active) return;
    drawingRef.current.active = false;
    drawingRef.current.snap = null;
    const cvs = canvasRef.current;
    const ctx = cvs?.getContext("2d");
    if (cvs && ctx) {
      setHistory((prev) => [...prev.slice(-(MAX_UNDO_SNAPSHOTS - 1)), ctx.getImageData(0, 0, cvs.width, cvs.height)]);
    }
  };

  const onPointerCancel = () => {
    if (!drawingRef.current.active) return;
    const cvs = canvasRef.current;
    const ctx = cvs?.getContext("2d");
    if (cvs && ctx && drawingRef.current.snap) {
      ctx.putImageData(drawingRef.current.snap, 0, 0);
    }
    drawingRef.current.active = false;
    drawingRef.current.snap = null;
  };

  const handleUndo = () => {
    if (history.length <= 1) return;
    const cvs = canvasRef.current;
    const ctx = cvs?.getContext("2d");
    if (!cvs || !ctx) return;
    const prev = history[history.length - 2];
    ctx.putImageData(prev, 0, 0);
    setHistory((h) => h.slice(0, -1));
  };

  const handleSave = () => {
    const cvs = canvasRef.current;
    if (!cvs) return;
    onSave(cvs.toDataURL("image/png"));
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={ru ? "Редактор разметки изображения" : "Image annotator"}
        className="miyori-card flex max-h-[92vh] w-full max-w-3xl flex-col border border-[var(--border)] bg-[var(--surface)] p-4 shadow-2xl"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-3">
          <div className="flex items-center gap-1.5">
            {(
              [
                { id: "arrow", label: ru ? "Указатель" : "Pointer", icon: Crosshair },
                { id: "rect", label: ru ? "Рамка" : "Box", icon: Square },
                { id: "pen", label: ru ? "Маркер" : "Pen", icon: Pencil },
                { id: "redact", label: ru ? "Скрыть" : "Redact", icon: EyeOff },
              ] as const
            ).map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTool(item.id)}
                  className={`inline-flex cursor-pointer items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium ${
                    tool === item.id
                      ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)]"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{item.label}</span>
                </button>
              );
            })}
            <div className="ml-2 flex items-center gap-1">
              {["#dc2626", "#f59e0b", "#16a34a", "#2563eb", "#ffffff"].map((c) => (
                <button
                  key={c}
                  type="button"
                  aria-label={ru ? `Цвет линии ${c}` : `Stroke color ${c}`}
                  aria-pressed={color === c}
                  onClick={() => setColor(c)}
                  className={`h-6 w-6 cursor-pointer rounded-full border ${
                    color === c ? "ring-2 ring-[var(--accent)] ring-offset-1" : "border-[var(--border-strong)]"
                  }`}
                  style={{ backgroundColor: c }}
                />
              ))}
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={handleUndo}
              disabled={history.length <= 1}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1.5 text-xs text-[var(--text-2)] disabled:opacity-40"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span>{ru ? "Отменить" : "Undo"}</span>
            </button>
            <button
              type="button"
              onClick={handleSave}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-[var(--on-accent)]"
            >
              <Check className="h-3.5 w-3.5" />
              <span>{ru ? "Готово" : "Apply"}</span>
            </button>
            <button
              type="button"
              aria-label={ru ? "Закрыть редактор" : "Close annotator"}
              onClick={onClose}
              className="cursor-pointer rounded-lg p-1.5 text-[var(--muted)] hover:text-[var(--text)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="mt-3 flex min-h-0 flex-1 items-center justify-center overflow-auto rounded-xl bg-black/20 p-2">
          <canvas
            ref={canvasRef}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerCancel}
            className="max-h-[70vh] max-w-full cursor-crosshair rounded-lg object-contain touch-none"
          />
        </div>
      </div>
    </div>
  );
}
