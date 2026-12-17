"use client";

import React, { useEffect, useState } from "react";
import { ArrowUpRight, Download, ExternalLink, Film, Image as ImageIcon, Loader2, RefreshCw, Upload, X } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { MediaItem } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

interface CreateStudioViewProps {
  mediaItems: MediaItem[];
  onRefreshMedia: () => Promise<void>;
  onSendPromptToChat: (text: string) => void;
}

export function CreateStudioView({
  mediaItems,
  onRefreshMedia,
  onSendPromptToChat,
}: CreateStudioViewProps) {
  const lang = usePrefsStore((s) => s.lang);
  const ru = lang !== "en";

  const [mode, setMode] = useState<"image" | "video" | "upscale">("image");
  const [modelPreset, setModelPreset] = useState("");
  const [framesRaw, setFramesRaw] = useState("39");
  const [scale, setScale] = useState<2 | 4>(2);
  const [restoreBlurry, setRestoreBlurry] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [negative, setNegative] = useState("blurry, low quality, distorted");
  const [ratio, setRatio] = useState<"1:1" | "16:9" | "9:16" | "4:3">("1:1");
  const [stepsRaw, setStepsRaw] = useState("20");
  const [seed, setSeed] = useState(-1);
  const [variants, setVariants] = useState<1 | 2 | 3 | 4>(1);
  const [sourceImage, setSourceImage] = useState("");
  const [running, setRunning] = useState(false);
  const [lastOutput, setLastOutput] = useState("");
  const [previewItem, setPreviewItem] = useState<MediaItem | null>(null);

  useEffect(() => {
    if (!previewItem) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPreviewItem(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [previewItem]);

  const modelChoices: Record<"image" | "video" | "upscale", { id: string; label: string }[]> = {
    image: [
      { id: "", label: ru ? "Авто (router default)" : "Auto (router default)" },
      { id: "flux2-klein", label: "flux2-klein" },
      { id: "z-image-turbo", label: "z-image-turbo" },
    ],
    video: [
      { id: "", label: ru ? "Авто (router default)" : "Auto (router default)" },
      { id: "minimax-h3", label: "minimax-h3" },
      { id: "minimax-h3-fast", label: "minimax-h3-fast" },
      { id: "minimax-h3-full", label: ru ? "minimax-h3-full (24GB HQ, без сжатия)" : "minimax-h3-full (24GB HQ)" },
      { id: "wan2.2-a14b", label: "wan2.2-a14b" },
      { id: "wan2.2-a14b-hq", label: ru ? "wan2.2-a14b-hq (28 шагов, без 4-step LoRA)" : "wan2.2-a14b-hq (28 steps, full MoE)" },
      { id: "wan2.2-5b", label: "wan2.2-5b" },
    ],
    upscale: [
      { id: "", label: ru ? "Авто (pulse2x)" : "Auto (pulse2x)" },
      { id: "pulse2x", label: "pulse2x" },
      { id: "realplksr", label: "realplksr" },
      { id: "dat2", label: "dat2" },
      { id: "kandinsky-sr", label: "kandinsky-sr" },
      { id: "artegra-dehalo", label: "artegra-dehalo" },
      { id: "relayvsr", label: "relayvsr" },
      { id: "seedvr2", label: "seedvr2" },
      { id: "artegra-v6", label: "artegra-v6" },
    ],
  };

  const switchMode = (next: "image" | "video" | "upscale") => {
    setMode(next);
    const valid = modelChoices[next].some((m) => m.id === modelPreset);
    if (!valid) setModelPreset("");
  };

  const dims = {
    "1:1": { w: 1024, h: 1024 },
    "16:9": { w: 1280, h: 720 },
    "9:16": { w: 720, h: 1280 },
    "4:3": { w: 1152, h: 864 },
  }[ratio];

  const handleUpload = (file: File | undefined) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        setSourceImage(reader.result);
        switchMode("upscale");
      }
    };
    reader.readAsDataURL(file);
  };

  const clampFrames = (raw: string): number => {
    const n = Number.parseInt(raw, 10);
    if (Number.isNaN(n)) return 39;
    return Math.max(9, Math.min(121, n));
  };

  const clampSteps = (raw: string): number => {
    const n = Number.parseInt(raw, 10);
    if (Number.isNaN(n)) return 20;
    return Math.max(1, Math.min(60, n));
  };

  const canRun = mode === "upscale" ? Boolean(sourceImage.trim()) : Boolean(prompt.trim());

  const submit = async () => {
    if (!canRun) return;
    const effFrames = clampFrames(framesRaw);
    const effSteps = clampSteps(stepsRaw);
    setFramesRaw(String(effFrames));
    setStepsRaw(String(effSteps));
    setRunning(true);
    setLastOutput("");
    try {
      const res = await api.generateMedia({
        mode,
        prompt: mode === "upscale" ? "" : prompt.trim(),
        negative_prompt: mode === "upscale" ? "" : negative.trim(),
        width: dims.w,
        height: dims.h,
        steps: effSteps,
        seed,
        source_image: mode === "upscale" ? sourceImage : "",
        model: modelPreset || undefined,
        frames: mode === "video" ? effFrames : undefined,
        scale: mode === "upscale" ? scale : undefined,
        variants: mode === "image" ? variants : undefined,
        restore_blurry: mode === "upscale" ? restoreBlurry : undefined,
      });
      if (res.ok === false) {
        throw new Error(res.error || res.content || "Media job failed on GPU 2");
      }
      setLastOutput(res.content || JSON.stringify(res));
      toast.success(ru ? "Генерация на GPU 2 завершена" : "Media job completed on GPU 2");
      await onRefreshMedia();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setLastOutput(msg);
      toast.error(msg);
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="h-full overflow-y-auto bg-[var(--bg)] p-4 sm:p-6">
      <div className="mx-auto max-w-5xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold text-[var(--text)]">
              {ru ? "Медиа-студия (генерация и редактура)" : "Create & Edit Media Studio"}
            </h1>
            <p className="text-sm text-[var(--muted)]">
              {ru
                ? "Генерация изображений и видео строго на "
                : "Dedicated image & video generation routed strictly to "}
              <span className="font-mono text-[var(--accent)]">GPU 2 · Media Router :8180</span>
            </p>
          </div>
          <button
            type="button"
            onClick={() => onRefreshMedia()}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--text-2)] hover:border-[var(--accent)]"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            <span>{ru ? "Обновить галерею" : "Refresh gallery"}</span>
          </button>
        </div>

        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="miyori-card space-y-4 border border-[var(--border)] bg-[var(--surface)] p-4 lg:col-span-5">
            <div className="grid grid-cols-3 gap-1.5 rounded-xl bg-[var(--surface-2)] p-1">
              {(
                [
                  { id: "image", label: ru ? "Создать" : "Image", icon: ImageIcon },
                  { id: "video", label: ru ? "Видео" : "Video", icon: Film },
                  { id: "upscale", label: ru ? "Апскейл" : "Upscale", icon: ArrowUpRight },
                ] as const
              ).map((tab) => {
                const Icon = tab.icon;
                const active = mode === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => switchMode(tab.id)}
                    className={`flex cursor-pointer items-center justify-center gap-1 rounded-lg py-1.5 text-xs font-medium transition-colors ${
                      active
                        ? "border border-[var(--accent-border)] bg-[var(--surface)] text-[var(--accent)] shadow-xs"
                        : "text-[var(--muted)] hover:text-[var(--text)]"
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    <span>{tab.label}</span>
                  </button>
                );
              })}
            </div>

            {mode === "upscale" && (
              <div className="rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--surface-2)] p-3 text-center">
                {sourceImage ? (
                  <div className="space-y-2">
                    <img
                      src={sourceImage.startsWith("api/media/") ? `/agent/${sourceImage}` : sourceImage}
                      alt="source to edit"
                      className="mx-auto max-h-40 rounded-lg border border-[var(--border)] object-contain"
                    />
                    <button
                      type="button"
                      onClick={() => setSourceImage("")}
                      className="cursor-pointer text-xs text-[var(--accent)] underline"
                    >
                      {ru ? "Очистить исходник" : "Clear source image"}
                    </button>
                  </div>
                ) : (
                  <label className="flex cursor-pointer flex-col items-center gap-1.5 py-2 text-xs text-[var(--muted)]">
                    <Upload className="h-5 w-5 text-[var(--accent)]" />
                    <span>{ru ? "Загрузите фото или выберите из галереи" : "Upload image or pick from gallery below"}</span>
                    <input
                      type="file"
                      accept="image/*"
                      className="hidden"
                      onChange={(e) => handleUpload(e.target.files?.[0])}
                    />
                  </label>
                )}
              </div>
            )}

            {mode !== "upscale" && (
              <>
                <div>
                  <label htmlFor="studio-prompt" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
                    {ru ? "Промпт" : "Prompt"}
                  </label>
                  <textarea
                    id="studio-prompt"
                    rows={4}
                    value={prompt}
                    onChange={(e) => setPrompt(e.target.value)}
                    placeholder={ru ? "Предметная съёмка в студии, мягкий свет..." : "Studio product shot, clean lighting..."}
                    className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--surface-2)] p-2.5 text-sm text-[var(--text)] placeholder:text-[var(--muted)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
                  />
                </div>

                <div>
                  <label htmlFor="studio-neg" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
                    {ru ? "Исключить (негативный промпт)" : "Negative Prompt"}
                  </label>
                  <input
                    id="studio-neg"
                    value={negative}
                    onChange={(e) => setNegative(e.target.value)}
                    className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
                  />
                </div>

                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label htmlFor="studio-ratio" className="mb-1 block text-[11px] text-[var(--muted)]">{ru ? "Формат" : "Aspect"}</label>
                    <select
                      id="studio-ratio"
                      value={ratio}
                      onChange={(e) => setRatio(e.target.value as "1:1" | "16:9" | "9:16" | "4:3")}
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 text-xs text-[var(--text)]"
                    >
                      <option value="1:1">1:1 (1024)</option>
                      <option value="16:9">16:9 HD</option>
                      <option value="9:16">9:16 Вертик.</option>
                      <option value="4:3">4:3 Студия</option>
                    </select>
                  </div>
                  <div>
                    <label htmlFor="studio-steps" className="mb-1 block text-[11px] text-[var(--muted)]">{ru ? "Шаги" : "Steps"}</label>
                    <input
                      id="studio-steps"
                      type="number"
                      min={1}
                      max={60}
                      value={stepsRaw}
                      onChange={(e) => setStepsRaw(e.target.value)}
                      onBlur={() => setStepsRaw(String(clampSteps(stepsRaw)))}
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs tabular-nums text-[var(--text)]"
                    />
                  </div>
                  <div>
                    <label htmlFor="studio-seed" className="mb-1 block text-[11px] text-[var(--muted)]">Seed</label>
                    <input
                      id="studio-seed"
                      type="number"
                      value={seed}
                      onChange={(e) => setSeed(Number(e.target.value))}
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs tabular-nums text-[var(--text)]"
                    />
                  </div>
                </div>
              </>
            )}

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block text-[11px] text-[var(--muted)]">{ru ? "Модель GPU 2" : "GPU 2 Model"}</label>
                <select
                  value={modelPreset}
                  onChange={(e) => setModelPreset(e.target.value)}
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs text-[var(--text)]"
                >
                  {modelChoices[mode].map((m) => (
                    <option key={m.id || "auto"} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </div>
              {mode === "image" && (
                <div>
                  <label htmlFor="studio-variants" className="mb-1 block text-[11px] text-[var(--muted)]">
                    {ru ? "Варианты" : "Variants"}
                  </label>
                  <select
                    id="studio-variants"
                    value={variants}
                    onChange={(e) => setVariants(Math.max(1, Math.min(4, Number(e.target.value) || 1)) as 1 | 2 | 3 | 4)}
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs text-[var(--text)]"
                  >
                    <option value={1}>1x</option>
                    <option value={2}>2x</option>
                    <option value={3}>3x</option>
                    <option value={4}>4x</option>
                  </select>
                </div>
              )}
              {mode === "video" && (
                <div>
                  <label className="mb-1 block text-[11px] text-[var(--muted)]">{ru ? "Кадры" : "Frames"}</label>
                  <input
                    type="number"
                    min={9}
                    max={121}
                    value={framesRaw}
                    onChange={(e) => setFramesRaw(e.target.value)}
                    onBlur={() => setFramesRaw(String(clampFrames(framesRaw)))}
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs text-[var(--text)]"
                  />
                </div>
              )}
              {mode === "upscale" && (
                <div>
                  <label className="mb-1 block text-[11px] text-[var(--muted)]">{ru ? "Масштаб" : "Scale"}</label>
                  <select
                    value={scale}
                    onChange={(e) => setScale(Number(e.target.value) === 4 ? 4 : 2)}
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs text-[var(--text)]"
                  >
                    <option value={2}>2x</option>
                    <option value={4}>4x</option>
                  </select>
                </div>
              )}
            </div>

            {mode === "upscale" && (
              <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text)]">
                <div>
                  <div className="font-medium">
                    {ru ? "Восстановить мыльный исходник" : "Restore blurry source"}
                  </div>
                  <div className="text-[11px] text-[var(--muted)]">
                    {ru
                      ? "Сжать раздутое 2K/4K-мыло до 1024px перед SR (выход до 4096px)"
                      : "Downscale bloated 2K/4K blur to 1024px before SR (max 4096px output)"}
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={restoreBlurry}
                  onChange={(e) => setRestoreBlurry(e.target.checked)}
                  className="accent-[var(--accent)]"
                />
              </label>
            )}

            <div className="flex gap-2">
              <button
                type="button"
                disabled={running || !canRun}
                onClick={submit}
                className="flex flex-1 cursor-pointer items-center justify-center gap-2 rounded-xl bg-[var(--accent)] py-2.5 text-sm font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-45"
              >
                {running ? <Loader2 className="h-4 w-4 animate-spin" /> : <ImageIcon className="h-4 w-4" />}
                <span>{running ? (ru ? "Генерация GPU 2…" : "Generating on GPU 2…") : ru ? "Запустить GPU 2" : "Run on GPU 2"}</span>
              </button>
              <button
                type="button"
                disabled={mode === "upscale" ? !sourceImage.trim() : !prompt.trim()}
                onClick={() =>
                  onSendPromptToChat(
                    mode === "upscale"
                      ? ru
                        ? `Выполни апскейл изображения (${scale}x${modelPreset ? `, модель ${modelPreset}` : ""}) через mcp__comfy__upscale_image для: ${sourceImage.startsWith("data:") ? "загруженного в студии изображения (используй текущий путь или сгенерируй сперва файл)" : sourceImage}`
                        : `Upscale image (${scale}x${modelPreset ? `, model ${modelPreset}` : ""}) via mcp__comfy__upscale_image for path: ${sourceImage.startsWith("data:") ? "uploaded studio image" : sourceImage}`
                      : ru
                        ? `Доработай и запусти генерацию (${mode}) на GPU 2 через mcp__comfy по описанию: ${prompt}`
                        : `Refine and run this ${mode} job on GPU 2 via mcp__comfy: ${prompt}`,
                  )
                }
                className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 text-xs font-medium text-[var(--text-2)] hover:border-[var(--accent)] disabled:opacity-45"
              >
                {ru ? "Через агента" : "Ask Agent"}
              </button>
            </div>

            {lastOutput && (
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5 font-mono text-xs text-[var(--text-2)]">
                {lastOutput}
              </div>
            )}
          </div>

          <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-4 lg:col-span-7">
            <h2 className="mb-3 text-sm font-semibold text-[var(--text)]">
              {ru ? "Галерея рабочей папки" : "Workspace Media Gallery"} ({mediaItems.length})
            </h2>
            {mediaItems.length === 0 ? (
              <div className="flex h-64 flex-col items-center justify-center rounded-xl border border-dashed border-[var(--border)] text-center text-sm text-[var(--muted)]">
                <ImageIcon className="mb-2 h-7 w-7 opacity-50" />
                <p>
                  {ru ? "Файлов пока нет в " : "No rendered media yet in "}
                  <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">workspace/media/</code>
                </p>
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {mediaItems.map((item) => (
                  <div
                    key={item.name}
                    className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface-2)]"
                  >
                    {item.kind === "video" ? (
                      <video src={`/agent/${item.url}`} controls className="h-44 w-full bg-black object-contain" />
                    ) : (
                      <button
                        type="button"
                        onClick={() => setPreviewItem(item)}
                        className="block w-full cursor-zoom-in bg-[var(--surface)]"
                        title={ru ? "Открыть во весь экран" : "Open full preview"}
                      >
                        <img src={`/agent/${item.url}`} alt={item.name} className="h-44 w-full object-contain" />
                      </button>
                    )}
                    <div className="flex items-center justify-between gap-2 border-t border-[var(--border)] px-3 py-2 text-xs">
                      <span className="truncate font-mono text-[var(--text-2)]" title={item.name}>
                        {item.name}
                      </span>
                      <div className="flex shrink-0 items-center gap-2">
                        <a
                          href={`/agent/${item.url}`}
                          target="_blank"
                          rel="noreferrer"
                          title={ru ? "Открыть в новой вкладке" : "Open in new tab"}
                          className="inline-flex items-center gap-1 text-[var(--muted)] hover:text-[var(--text)]"
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                        </a>
                        <a
                          href={`/agent/${item.url}`}
                          download={item.name}
                          title={ru ? "Скачать" : "Download"}
                          className="inline-flex items-center gap-1 text-[var(--muted)] hover:text-[var(--text)]"
                        >
                          <Download className="h-3.5 w-3.5" />
                        </a>
                        {item.kind === "image" && (
                          <button
                            type="button"
                            onClick={() => {
                              setSourceImage(item.url);
                              switchMode("upscale");
                            }}
                            className="cursor-pointer text-[var(--accent)] hover:underline"
                          >
                            {ru ? "Апскейл 2x/4x" : "Upscale"}
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {previewItem && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-xs"
          onClick={() => setPreviewItem(null)}
        >
          <div
            className="flex max-h-[92vh] max-w-[92vw] flex-col overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--surface)] shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-2.5 text-xs">
              <span className="truncate font-mono text-[var(--text)]">{previewItem.name}</span>
              <div className="flex shrink-0 items-center gap-2">
                <a
                  href={`/agent/${previewItem.url}`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text)] hover:border-[var(--accent)]"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  <span>{ru ? "Открыть" : "Open"}</span>
                </a>
                <a
                  href={`/agent/${previewItem.url}`}
                  download={previewItem.name}
                  className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 py-1 font-medium text-white hover:bg-[var(--accent-hover)]"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>{ru ? "Скачать" : "Download"}</span>
                </a>
                <button
                  type="button"
                  onClick={() => setPreviewItem(null)}
                  aria-label={ru ? "Закрыть" : "Close"}
                  className="cursor-pointer rounded-lg p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <div className="overflow-auto bg-black/40 p-2">
              <img
                src={`/agent/${previewItem.url}`}
                alt={previewItem.name}
                className="max-h-[80vh] max-w-[88vw] object-contain"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
