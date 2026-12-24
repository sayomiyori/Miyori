"use client";

import React, { useCallback, useEffect, useState } from "react";
import { ArrowUpRight, Download, ExternalLink, Film, Image as ImageIcon, Layers, Loader2, RefreshCw, Upload, X } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { MediaItem, StudioFlowResultItem, StudioFlowStatus, StudioFlowTrack } from "@/lib/types";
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

  const [mode, setMode] = useState<"image" | "video" | "upscale" | "studio2k">("image");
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

  // StudioFlow-2K state
  const [studioSources, setStudioSources] = useState<{ id: string; src: string; label: string }[]>([]);
  const [sfTrack, setSfTrack] = useState<StudioFlowTrack>("dat2_iclight_studio");
  const [sfTargetSize, setSfTargetSize] = useState<1024 | 1536 | 2048>(2048);
  const [sfMatting, setSfMatting] = useState<"birefnet" | "floodfill">("birefnet");
  const [sfAutoLevel, setSfAutoLevel] = useState(true);
  const [sfLightMix, setSfLightMix] = useState(0.45);
  const [sfOccupancy, setSfOccupancy] = useState<0.75 | 0.82 | 0.88>(0.82);
  const [sfShadow, setSfShadow] = useState(true);
  const [sfCreativity, setSfCreativity] = useState<1 | 2 | 3>(2);
  const [sfStatus, setSfStatus] = useState<StudioFlowStatus | null>(null);
  const [sfChecking, setSfChecking] = useState(false);
  const [sfResults, setSfResults] = useState<StudioFlowResultItem[]>([]);

  const checkStudioFlowStatus = useCallback(async () => {
    setSfChecking(true);
    try {
      const res = await api.getStudioFlowStatus();
      setSfStatus(res);
    } catch (e) {
      setSfStatus({
        ok: false,
        online: false,
        worker_url: "http://127.0.0.1:8190",
        error: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setSfChecking(false);
    }
  }, []);

  useEffect(() => {
    if (mode === "studio2k") {
      void checkStudioFlowStatus();
    }
  }, [mode, checkStudioFlowStatus]);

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

  const switchMode = (next: "image" | "video" | "upscale" | "studio2k") => {
    setMode(next);
    if (next !== "studio2k") {
      const valid = modelChoices[next].some((m) => m.id === modelPreset);
      if (!valid) setModelPreset("");
    }
  };

  const handleStudioUpload = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    Array.from(files)
      .slice(0, 20)
      .forEach((file) => {
        const reader = new FileReader();
        reader.onload = () => {
          if (typeof reader.result !== "string") return;
          const dataUrl = reader.result;
          setStudioSources((prev) => {
            if (prev.length >= 20) return prev;
            const id = `${file.name}_${file.size}_${Math.random().toString(36).slice(2, 7)}`;
            return [...prev, { id, src: dataUrl, label: file.name }];
          });
        };
        reader.readAsDataURL(file);
      });
  };

  const addGalleryToStudio = (item: MediaItem) => {
    setStudioSources((prev) => {
      if (prev.some((s) => s.src === item.url)) return prev;
      if (prev.length >= 20) return prev;
      return [...prev, { id: item.name, src: item.url, label: item.name }];
    });
    switchMode("studio2k");
  };

  const studioTracks: { id: StudioFlowTrack; label: string; desc: string }[] = [
    {
      id: "dat2_iclight_studio",
      label: ru ? "DAT-2 + IC-Light Студия" : "DAT-2 + IC-Light Studio",
      desc: ru
        ? "Выравнивание, снятие бликов вспышки, мягкий софтбокс и блокировка цвета Lab"
        : "Auto-level, de-flash, softbox relight, and CIE Lab color lock",
    },
    {
      id: "dat2_bf16",
      label: "DAT-2 BF16",
      desc: ru
        ? "Чистый 4x апскейл на белом студийном холсте с тенью (BF16)"
        : "Crisp 4x SR on white studio canvas with contact shadow (BF16)",
    },
    {
      id: "realplksr",
      label: ru ? "RealPLKSR (быстрый)" : "RealPLKSR (fast)",
      desc: ru
        ? "Максимальная скорость (~0.55 с/фото) для массовых каталогов"
        : "Fastest 4x deblur (~0.55s/SKU) for large product catalogs",
    },
    {
      id: "kandinsky_hybrid",
      label: "Kandinsky ImageSR 2.0",
      desc: ru
        ? "Диффузионное восстановление 2K с частотным смешиванием и Lab-защитой"
        : "Diffusion 2K restoration with frequency-separated blend and Lab lock",
    },
  ];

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

  const canRun =
    mode === "studio2k"
      ? studioSources.length > 0
      : mode === "upscale"
        ? Boolean(sourceImage.trim())
        : Boolean(prompt.trim());

  const submitStudioFlow = async () => {
    if (studioSources.length === 0) return;
    setRunning(true);
    setLastOutput("");
    setSfResults([]);
    try {
      const res = await api.runStudioFlow({
        source_images: studioSources.map((s) => s.src),
        track: sfTrack,
        target_size: sfTargetSize,
        matting: sfMatting,
        auto_level: sfAutoLevel,
        light_mix: sfLightMix,
        occupancy: sfOccupancy,
        add_contact_shadow: sfShadow,
        creativity: sfCreativity,
      });
      if (!res.ok) {
        throw new Error(res.error || "StudioFlow-2K failed");
      }
      setSfResults(res.items || []);
      toast.success(
        ru
          ? `Студия 2K завершена: ${res.items.length} фото`
          : `StudioFlow-2K finished: ${res.items.length} image(s)`,
      );
      await onRefreshMedia();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setLastOutput(msg);
      toast.error(msg);
    } finally {
      setRunning(false);
    }
  };

  const submit = async () => {
    if (mode === "studio2k") {
      await submitStudioFlow();
      return;
    }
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
            <div className="grid grid-cols-2 gap-1.5 rounded-xl bg-[var(--surface-2)] p-1 sm:grid-cols-4">
              {(
                [
                  { id: "image", label: ru ? "Создать" : "Image", icon: ImageIcon },
                  { id: "video", label: ru ? "Видео" : "Video", icon: Film },
                  { id: "upscale", label: ru ? "Апскейл" : "Upscale", icon: ArrowUpRight },
                  { id: "studio2k", label: ru ? "Студия 2K" : "Studio 2K", icon: Layers },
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

            {mode === "studio2k" && (
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs">
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        sfStatus?.online ? "bg-emerald-500" : "bg-amber-500"
                      }`}
                    />
                    <span className="truncate text-[var(--text-2)]">
                      {sfChecking
                        ? ru
                          ? "Проверка StudioFlow-2K…"
                          : "Checking StudioFlow-2K…"
                        : sfStatus?.online
                          ? ru
                            ? `StudioFlow-2K онлайн (${sfStatus.device || "ready"})`
                            : `StudioFlow-2K online (${sfStatus.device || "ready"})`
                          : ru
                            ? "Воркер StudioFlow-2K не запущен (bin/miyori-studioflow-worker.py)"
                            : "StudioFlow-2K worker offline (bin/miyori-studioflow-worker.py)"}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void checkStudioFlowStatus()}
                    disabled={sfChecking}
                    className="shrink-0 cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-[11px] text-[var(--text-2)] hover:border-[var(--accent)]"
                  >
                    {ru ? "Обновить" : "Check"}
                  </button>
                </div>

                <div className="rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--surface-2)] p-3">
                  {studioSources.length > 0 && (
                    <div className="mb-2.5 space-y-2">
                      <div className="flex items-center justify-between text-xs text-[var(--text-2)]">
                        <span>
                          {ru
                            ? `В очереди: ${studioSources.length} фото`
                            : `Queued: ${studioSources.length} image(s)`}
                        </span>
                        <button
                          type="button"
                          onClick={() => setStudioSources([])}
                          className="cursor-pointer text-[11px] text-[var(--accent)]"
                        >
                          {ru ? "Очистить всё" : "Clear all"}
                        </button>
                      </div>
                      <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                        {studioSources.map((srcItem) => (
                          <div
                            key={srcItem.id}
                            className="relative overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--surface)] p-1"
                          >
                            <img
                              src={srcItem.src.startsWith("api/media/") ? `/agent/${srcItem.src}` : srcItem.src}
                              alt={srcItem.label}
                              className="h-14 w-full object-contain"
                            />
                            <button
                              type="button"
                              onClick={() =>
                                setStudioSources((prev) => prev.filter((x) => x.id !== srcItem.id))
                              }
                              aria-label={ru ? "Удалить" : "Remove"}
                              className="absolute top-0.5 right-0.5 cursor-pointer rounded-full bg-black/70 p-0.5 text-white hover:bg-black"
                            >
                              <X className="h-3 w-3" />
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                  <label className="flex cursor-pointer flex-col items-center gap-1.5 py-2 text-center text-xs text-[var(--muted)]">
                    <Upload className="h-5 w-5 text-[var(--accent)]" />
                    <span>
                      {ru
                        ? "Загрузите 1–20 фото товаров или добавьте из галереи"
                        : "Upload 1–20 product photos or add from gallery"}
                    </span>
                    <input
                      type="file"
                      accept="image/*"
                      multiple
                      className="hidden"
                      onChange={(e) => {
                        handleStudioUpload(e.target.files);
                        e.target.value = "";
                      }}
                    />
                  </label>
                </div>

                <div>
                  <label htmlFor="sf-track" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
                    {ru ? "Пайплайн обработки" : "Processing Track"}
                  </label>
                  <select
                    id="sf-track"
                    value={sfTrack}
                    onChange={(e) => setSfTrack(e.target.value as StudioFlowTrack)}
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs text-[var(--text)]"
                  >
                    {studioTracks.map((tr) => (
                      <option key={tr.id} value={tr.id}>
                        {tr.label}
                      </option>
                    ))}
                  </select>
                  <p className="mt-1 text-[11px] text-[var(--muted)]">
                    {studioTracks.find((tr) => tr.id === sfTrack)?.desc}
                  </p>
                </div>

                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label htmlFor="sf-size" className="mb-1 block text-[11px] text-[var(--muted)]">
                      {ru ? "Холст" : "Canvas"}
                    </label>
                    <select
                      id="sf-size"
                      value={sfTargetSize}
                      onChange={(e) =>
                        setSfTargetSize((Number(e.target.value) as 1024 | 1536 | 2048) || 2048)
                      }
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs text-[var(--text)]"
                    >
                      <option value={2048}>2048x2048</option>
                      <option value={1536}>1536x1536</option>
                      <option value={1024}>1024x1024</option>
                    </select>
                  </div>
                  <div>
                    <label htmlFor="sf-matting" className="mb-1 block text-[11px] text-[var(--muted)]">
                      {ru ? "Вырезка фона" : "Matting"}
                    </label>
                    <select
                      id="sf-matting"
                      value={sfMatting}
                      onChange={(e) =>
                        setSfMatting(e.target.value === "floodfill" ? "floodfill" : "birefnet")
                      }
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 text-xs text-[var(--text)]"
                    >
                      <option value="birefnet">BiRefNet</option>
                      <option value="floodfill">Floodfill</option>
                    </select>
                  </div>
                  <div>
                    <label htmlFor="sf-occ" className="mb-1 block text-[11px] text-[var(--muted)]">
                      {ru ? "Заполнение" : "Occupancy"}
                    </label>
                    <select
                      id="sf-occ"
                      value={sfOccupancy}
                      onChange={(e) =>
                        setSfOccupancy((Number(e.target.value) as 0.75 | 0.82 | 0.88) || 0.82)
                      }
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs text-[var(--text)]"
                    >
                      <option value={0.75}>75%</option>
                      <option value={0.82}>82%</option>
                      <option value={0.88}>88%</option>
                    </select>
                  </div>
                </div>

                {sfTrack === "dat2_iclight_studio" && (
                  <div className="space-y-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
                    <label className="flex cursor-pointer items-center justify-between gap-2 text-xs text-[var(--text)]">
                      <span>{ru ? "Автовыравнивание горизонта" : "Auto-level product horizon"}</span>
                      <input
                        type="checkbox"
                        checked={sfAutoLevel}
                        onChange={(e) => setSfAutoLevel(e.target.checked)}
                        className="accent-[var(--accent)]"
                      />
                    </label>
                    <div>
                      <div className="mb-1 flex items-center justify-between text-[11px] text-[var(--muted)]">
                        <span>{ru ? "Сила студийного света (IC-Light)" : "Studio Relight Mix"}</span>
                        <span className="font-mono">{sfLightMix.toFixed(2)}</span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={0.8}
                        step={0.05}
                        value={sfLightMix}
                        onChange={(e) => setSfLightMix(Number(e.target.value))}
                        className="w-full accent-[var(--accent)]"
                      />
                    </div>
                  </div>
                )}

                {sfTrack === "kandinsky_hybrid" && (
                  <div>
                    <label htmlFor="sf-creativity" className="mb-1 block text-[11px] text-[var(--muted)]">
                      {ru ? "Креативность Kandinsky" : "Kandinsky Creativity"}
                    </label>
                    <select
                      id="sf-creativity"
                      value={sfCreativity}
                      onChange={(e) => setSfCreativity((Number(e.target.value) as 1 | 2 | 3) || 2)}
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs text-[var(--text)]"
                    >
                      <option value={1}>1 (conservative)</option>
                      <option value={2}>2 (balanced)</option>
                      <option value={3}>3 (detailed)</option>
                    </select>
                  </div>
                )}

                <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text)]">
                  <span>{ru ? "Мягкая контактная тень на полу" : "Studio floor contact shadow"}</span>
                  <input
                    type="checkbox"
                    checked={sfShadow}
                    onChange={(e) => setSfShadow(e.target.checked)}
                    className="accent-[var(--accent)]"
                  />
                </label>
              </div>
            )}

            {mode !== "upscale" && mode !== "studio2k" && (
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

            {mode !== "studio2k" && (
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
            )}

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
                {running ? <Loader2 className="h-4 w-4 animate-spin" /> : mode === "studio2k" ? <Layers className="h-4 w-4" /> : <ImageIcon className="h-4 w-4" />}
                <span>
                  {running
                    ? mode === "studio2k"
                      ? ru
                        ? "Обработка Студия 2K…"
                        : "Running StudioFlow-2K…"
                      : ru
                        ? "Генерация GPU 2…"
                        : "Generating on GPU 2…"
                    : mode === "studio2k"
                      ? ru
                        ? `Запустить Студию 2K (${studioSources.length})`
                        : `Run Studio 2K (${studioSources.length})`
                      : ru
                        ? "Запустить GPU 2"
                        : "Run on GPU 2"}
                </span>
              </button>
              {mode !== "studio2k" && (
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
              )}
            </div>

            {mode === "studio2k" && sfResults.length > 0 && (
              <div className="space-y-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5 text-xs">
                <div className="font-medium text-[var(--text)]">
                  {ru ? "Результаты StudioFlow-2K" : "StudioFlow-2K Results"} ({sfResults.length})
                </div>
                <div className="space-y-1.5">
                  {sfResults.map((r) => (
                    <button
                      key={r.name}
                      type="button"
                      onClick={() =>
                        setPreviewItem({
                          name: r.name,
                          kind: "image",
                          size: r.bytes || 0,
                          mtime: Date.now() / 1000,
                          url: r.url,
                        })
                      }
                      className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-left hover:border-[var(--accent)]"
                    >
                      <span className="truncate font-mono text-[var(--text)]">{r.name}</span>
                      <span className="shrink-0 font-mono text-[11px] text-[var(--muted)]">
                        {r.out_size ? `${r.out_size[0]}x${r.out_size[1]}` : "2K"} ·{" "}
                        {r.elapsed_sec != null ? `${r.elapsed_sec}s` : ""} ·{" "}
                        {r.mean_delta_e != null ? `dE ${r.mean_delta_e}` : ""}
                        {r.deskew_angle_deg ? ` · ${r.deskew_angle_deg}°` : ""}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}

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
                          <>
                            <button
                              type="button"
                              onClick={() => addGalleryToStudio(item)}
                              className="cursor-pointer text-[var(--text-2)] hover:text-[var(--accent)]"
                            >
                              {ru ? "Студия 2K" : "Studio 2K"}
                            </button>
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
                          </>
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
