"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Download, Eye, Film, Image as ImageIcon, Layers, Loader2, Maximize2, RefreshCw, Upload, X } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useFocusTrap } from "@/lib/use-focus-trap";
import type { MediaItem, StudioFlowResultItem, StudioFlowStatus, StudioFlowTrack } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

function mediaHref(url: string) {
  return url.startsWith("/agent/") ? url : "/agent/" + url.replace(/^\/+/, "");
}

function StudioThumbnail({ item, ru }: { item: MediaItem; ru: boolean }) {
  const [unavailable, setUnavailable] = useState(false);
  return (
    <div className="relative grid aspect-[4/3] place-items-center overflow-hidden bg-[var(--surface-2)]">
      {unavailable ? (
        <span className="px-3 text-center text-xs text-[var(--muted)]">
          {ru ? "Предпросмотр недоступен" : "Preview unavailable"}
        </span>
      ) : item.kind === "video" ? (
        <video src={mediaHref(item.url)} muted playsInline preload="none"
          className="h-full w-full object-contain p-2" onError={() => setUnavailable(true)} />
      ) : (
        <img src={mediaHref(item.url)} alt="" loading="lazy" decoding="async"
          className="h-full w-full object-contain p-2" onError={() => setUnavailable(true)} />
      )}
    </div>
  );
}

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
  const [seedRaw, setSeedRaw] = useState("-1");
  const parseSeed = (val: string) => {
    const trimmed = val.trim();
    if (!/^-?\d+$/.test(trimmed)) return -1;
    const n = Number(trimmed);
    if (!Number.isSafeInteger(n) || n < -1) return -1;
    return Math.min(2147483647, n);
  };
  const [variants, setVariants] = useState<1 | 2 | 3 | 4>(1);
  const [sourceImage, setSourceImage] = useState("");
  const [running, setRunning] = useState(false);
  const [askingAgent, setAskingAgent] = useState(false);
  const [lastOutput, setLastOutput] = useState("");
  const [previewItem, setPreviewItem] = useState<MediaItem | null>(null);
  const previewDialogRef = useRef<HTMLDivElement>(null);
  useFocusTrap(previewDialogRef, Boolean(previewItem));
  const [galleryFilter, setGalleryFilter] = useState<"all" | "image" | "video" | "upscale">("all");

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
      if (e.defaultPrevented) return;
      if (e.key === "Escape") {
        e.preventDefault();
        setPreviewItem(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [previewItem]);

  const modelChoices: Record<"image" | "video" | "upscale", { id: string; label: string }[]> = {
    image: [
      { id: "", label: ru ? "Авто (по умолчанию)" : "Auto (router default)" },
      { id: "flux2-klein", label: "flux2-klein" },
      { id: "z-image-turbo", label: "z-image-turbo" },
    ],
    video: [
      { id: "", label: ru ? "Авто (по умолчанию)" : "Auto (router default)" },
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
    ],
  };

  const switchMode = (next: "image" | "video" | "upscale" | "studio2k") => {
    setMode(next);
    setLastOutput("");
    if (next !== "studio2k") {
      const valid = modelChoices[next].some((m) => m.id === modelPreset);
      if (!valid) setModelPreset("");
    }
  };

  const modeGuides = {
    image: ru ? "Создайте изображение по описанию, например кадр товара или фон для макета." : "Create an image from a description, such as a product shot or a background.",
    video: ru ? "Опишите сцену и движение в коротком клипе. Количество кадров задаёт его длину." : "Describe the scene and motion of a short clip. Frame count sets its length.",
    upscale: ru ? "Увеличьте готовое фото в 2 или 4 раза. Выберите модель под тип исходника." : "Enlarge an existing image 2× or 4×. Pick a model for your source.",
    studio2k: ru ? "Обработайте до 20 фото товаров. Студия отделит объект от фона и выровняет кадрирование." : "Process up to 20 product photos. Studio separates the subject from its background and fits the framing.",
  };
  const modelGuides: Record<string, [string, string]> = {
    image: ["Профиль генерации изображений, выбранный на сервере.", "Use the server's default image profile."],
    video: ["Профиль генерации видео, выбранный на сервере.", "Use the server's default video profile."],
    upscale: ["Pulse2x — быстрый старт для обычных фотографий.", "Pulse2x is the fast default for ordinary photos."],
    "flux2-klein": ["Быстрые эскизы предметных кадров и вариантов композиции.", "Quick product concepts and composition variations."],
    "z-image-turbo": ["Альтернативный рендер, если у первого результата не подошли свет или фактура.", "Try a different rendering of light and texture."],
    "minimax-h3": ["Базовый выбор для короткой сцены с движением.", "A starting point for short scenes with motion."],
    "minimax-h3-fast": ["Быстрая проверка движения и постановки кадра.", "Quick checks of motion and framing."],
    "minimax-h3-full": ["Полный профиль для итогового клипа. Выполняется дольше.", "Full profile for a final clip. Takes longer."],
    "wan2.2-a14b": ["Другой вариант для сцен со сложным движением.", "An alternative for scenes with complex motion."],
    "wan2.2-a14b-hq": ["Расширенный прогон Wan для итоговых кадров.", "A longer Wan pass for final footage."],
    "wan2.2-5b": ["Компактный профиль Wan для черновых прогонов.", "A compact Wan profile for draft runs."],
    pulse2x: ["Быстрое увеличение обычных фото с сохранением общего вида.", "Fast enlargement for ordinary photos."],
    realplksr: ["Начните с этой модели, если на исходнике заметно размытие.", "Start here if the source is visibly blurry."],
    dat2: ["Попробуйте на фото с мелким рисунком, швами и текстурой.", "Try on fine patterns, seams and textures."],
    "kandinsky-sr": ["Восстанавливает детали небольшого исходника. Сверьте результат с оригиналом.", "Restores details in small sources. Compare the result with your original."],
    "artegra-dehalo": ["Для картинок со светлым ореолом по контуру после резкости.", "For images with bright halos around sharpened edges."],
  };
  const resultLabels: Record<NonNullable<MediaItem["result_type"]>, string> = {
    image: ru ? "Созданное фото" : "Generated image",
    video: ru ? "Видео" : "Video",
    upscale: ru ? "Апскейл" : "Upscale",
    studio2k: ru ? "Студия 2K" : "Studio 2K",
    legacy: ru ? "Ранее обработано" : "Earlier result",
  };
  const gallery = mediaItems.filter((item) => item.result_type && (
    galleryFilter === "all" || (galleryFilter === "upscale"
      ? item.result_type === "upscale" || item.result_type === "studio2k"
      : item.kind === galleryFilter)
  ));

  const handleStudioUpload = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const allFiles = Array.from(files);
    if (allFiles.length > 20) {
      toast.info(ru ? "Можно загрузить не более 20 фото за раз" : "Up to 20 photos can be uploaded at once");
    }
    allFiles
      .slice(0, 20)
      .forEach((file) => {
        if (file.size > 30 * 1024 * 1024) {
          toast.error(ru ? `Файл слишком большой (лимит 30 МБ): ${file.name}` : `File too large (30 MB limit): ${file.name}`);
          return;
        }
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
        ? "Быстрая обработка серии каталожных фото"
        : "Quick processing for batches of catalog photos",
    },
    {
      id: "kandinsky_hybrid",
      label: "Kandinsky ImageSR 2.0",
      desc: ru
        ? "Для маленьких фото, где нужно восстановить детали. Проверьте надписи и контуры товара"
        : "For small images that need detail restoration. Check product lettering and outlines",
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
    const effSeed = parseSeed(seedRaw);
    setFramesRaw(String(effFrames));
    setStepsRaw(String(effSteps));
    setSeedRaw(String(effSeed));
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
        seed: effSeed,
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

  const handleAskAgent = async () => {
    if (askingAgent || running) return;
    setAskingAgent(true);
    try {
      if (mode === "upscale") {
        if (!sourceImage.trim()) return;
        let targetPath = sourceImage;
        if (sourceImage.startsWith("data:")) {
          try {
            const resp = await fetch(sourceImage);
            const blob = await resp.blob();
            const ext = blob.type.split("/")[1]?.replace("jpeg", "jpg") || "png";
            const file = new File([blob], `studio-source-${Date.now()}.${ext}`, { type: blob.type || "image/png" });
            const uploaded = await api.uploadWorkspaceFile(file);
            targetPath = uploaded.workspace_path;
          } catch (e) {
            toast.error(e instanceof Error ? e.message : ru ? "Не удалось загрузить исходник" : "Failed to upload source image");
            return;
          }
        }
        onSendPromptToChat(
          ru
            ? `Выполни апскейл изображения (${scale}x${modelPreset ? `, модель ${modelPreset}` : ""}) через mcp__comfy__upscale_image для: ${targetPath}`
            : `Upscale image (${scale}x${modelPreset ? `, model ${modelPreset}` : ""}) via mcp__comfy__upscale_image for path: ${targetPath}`,
        );
        return;
      }
      if (!prompt.trim()) return;
      onSendPromptToChat(
        ru
          ? `Доработай и запусти генерацию (${mode}) на GPU 2 через mcp__comfy по описанию: ${prompt}`
          : `Refine and run this ${mode} job on GPU 2 via mcp__comfy: ${prompt}`,
      );
    } finally {
      setAskingAgent(false);
    }
  };

  return (
    <div className="h-full overflow-y-auto bg-[var(--bg)] p-4 sm:p-6">
      <div className="w-full space-y-6 px-1 md:px-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold text-[var(--text)]">
              {ru ? "Медиа-студия" : "Media Studio"}
            </h1>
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

        <div className="grid items-start gap-6 lg:grid-cols-[minmax(20rem,26rem)_minmax(0,1fr)]">
          <div className="miyori-card min-w-0 space-y-4 border border-[var(--border)] bg-[var(--surface)] p-4">
            <div className="grid grid-cols-2 gap-1.5 rounded-xl bg-[var(--surface-2)] p-1 sm:grid-cols-4">
              {(
                [
                  { id: "image", label: ru ? "Создать" : "Image", icon: ImageIcon },
                  { id: "video", label: ru ? "Видео" : "Video", icon: Film },
                  { id: "upscale", label: ru ? "Апскейл" : "Upscale", icon: Maximize2 },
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
                    aria-pressed={active}
                    className={`flex cursor-pointer items-center justify-center gap-1 rounded-lg py-1.5 text-xs font-medium transition-colors ${
                      active
                        ? "border border-[var(--accent-border)] bg-[var(--surface)] text-[var(--accent)] shadow-xs"
                        : "text-[var(--muted)] hover:text-[var(--text)]"
                    }`}
                  >
                    <Icon aria-hidden="true" className="h-4 w-4" />
                    <span>{tab.label}</span>
                  </button>
                );
              })}
            </div>

            <p className="text-sm leading-5 text-[var(--text-2)]">{modeGuides[mode]}</p>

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
                      className="cursor-pointer rounded-lg border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2.5 py-1 text-xs font-medium text-[var(--accent)] transition-colors hover:bg-[var(--accent)] hover:text-[var(--on-accent)]"
                    >
                      {ru ? "Очистить исходник" : "Clear source image"}
                    </button>
                  </div>
                ) : (
                  <label className="flex cursor-pointer flex-col items-center gap-1.5 rounded-lg py-2 text-xs text-[var(--muted)] focus-within:ring-2 focus-within:ring-[var(--accent)]">
                    <Upload className="h-5 w-5 text-[var(--accent)]" />
                    <span>{ru ? "Загрузите фото или выберите из галереи" : "Upload image or pick from gallery below"}</span>
                    <input
                      type="file"
                      accept="image/*"
                      className="sr-only"
                      onChange={(e) => {
                        handleUpload(e.target.files?.[0]);
                        e.currentTarget.value = "";
                      }}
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
                      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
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
                              className="absolute top-0.5 right-0.5 inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-full bg-black/70 p-0.5 text-white hover:bg-black"
                            >
                              <X className="h-3 w-3" />
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                  <label className="flex cursor-pointer flex-col items-center gap-1.5 rounded-lg py-2 text-center text-xs text-[var(--muted)] focus-within:ring-2 focus-within:ring-[var(--accent)]">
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
                      className="sr-only"
                      onChange={(e) => {
                        handleStudioUpload(e.target.files);
                        e.currentTarget.value = "";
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

                <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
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
                        aria-label={ru ? "Сила студийного света" : "Studio Relight Mix"}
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
                      <option value={1}>{ru ? "1 (аккуратно)" : "1 (conservative)"}</option>
                      <option value={2}>{ru ? "2 (баланс)" : "2 (balanced)"}</option>
                      <option value={3}>{ru ? "3 (детально)" : "3 (detailed)"}</option>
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

                <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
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
                      <option value="9:16">{ru ? "9:16 Вертик." : "9:16 Portrait"}</option>
                      <option value="4:3">{ru ? "4:3 Студия" : "4:3 Studio"}</option>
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
                      type="text"
                      inputMode="numeric"
                      value={seedRaw}
                      onChange={(e) => setSeedRaw(e.target.value)}
                      onBlur={() => setSeedRaw(String(parseSeed(seedRaw)))}
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 font-mono text-xs tabular-nums text-[var(--text)]"
                    />
                  </div>
                </div>
              </>
            )}

            {mode !== "studio2k" && (
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label htmlFor="studio-model" className="mb-1 block text-xs text-[var(--text-2)]">{ru ? "Модель" : "Model"}</label>
                  <select
                    id="studio-model"
                    aria-describedby="studio-model-guide"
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
                  <label htmlFor="studio-frames" className="mb-1 block text-[11px] text-[var(--muted)]">{ru ? "Кадры" : "Frames"}</label>
                  <input
                    id="studio-frames"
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
                  <label htmlFor="studio-scale" className="mb-1 block text-[11px] text-[var(--muted)]">{ru ? "Масштаб" : "Scale"}</label>
                  <select
                    id="studio-scale"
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

            {mode !== "studio2k" && (
              <p id="studio-model-guide" className="text-xs leading-5 text-[var(--text-2)]">
                {(modelGuides[modelPreset] ?? modelGuides[mode])[ru ? 0 : 1]}
              </p>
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
                className="flex flex-1 cursor-pointer items-center justify-center gap-2 rounded-xl bg-[var(--accent)] py-2.5 text-sm font-medium text-[var(--on-accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45"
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
                disabled={askingAgent || running || (mode === "upscale" ? !sourceImage.trim() : !prompt.trim())}
                onClick={() => void handleAskAgent()}
                className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 text-xs font-medium text-[var(--text-2)] hover:border-[var(--accent)] disabled:opacity-45"
              >
                {askingAgent ? (ru ? "Отправка…" : "Sending…") : ru ? "Через агента" : "Ask Agent"}
              </button>
              )}
            </div>

            {lastOutput && (
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5 font-mono text-xs text-[var(--text-2)]">
                {lastOutput}
              </div>
            )}
          </div>

          <section aria-labelledby="studio-results" className="min-w-0 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 id="studio-results" className="text-base font-semibold text-[var(--text)]">
                {ru ? "Результаты" : "Results"} <span className="ml-1 text-sm font-normal tabular-nums text-[var(--muted)]">{gallery.length}</span>
              </h2>
              <div className="flex flex-wrap gap-1">
                {([
                  ["all", ru ? "Все" : "All"],
                  ["image", ru ? "Фото" : "Images"],
                  ["video", ru ? "Видео" : "Video"],
                  ["upscale", ru ? "Апскейлы" : "Upscales"],
                ] as const).map(([id, label]) => (
                  <button key={id} type="button" aria-pressed={galleryFilter === id}
                    onClick={() => setGalleryFilter(id)}
                    className={"rounded-lg border px-3 py-1.5 text-xs transition-colors " + (galleryFilter === id
                      ? "border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--text)]"
                      : "border-transparent text-[var(--muted)] hover:text-[var(--text)]")}>
                    {label}
                  </button>
                ))}
              </div>
            </div>
            {gallery.length === 0 ? (
              <div className="flex min-h-48 flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-[var(--border)] p-4 text-center text-sm text-[var(--muted)]">
                <p>
                  {galleryFilter === "all"
                    ? (ru ? "Здесь появятся созданные и обработанные файлы" : "Generated and processed files will appear here")
                    : (ru ? "В этой категории пока нет результатов" : "No results in this category yet")}
                </p>
                {galleryFilter !== "all" && (
                  <button
                    type="button"
                    onClick={() => setGalleryFilter("all")}
                    className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--text)] hover:border-[var(--accent)]"
                  >
                    {ru ? "Сбросить фильтр" : "Reset filter"}
                  </button>
                )}
              </div>
            ) : (
              <div className="grid gap-4" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 228px), 1fr))" }}>
                {gallery.map((item) => {
                  const output = sfResults.find((result) => result.name === item.name);
                  return (
                    <article key={item.name} className="min-w-0 overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
                      <button type="button" onClick={() => setPreviewItem(item)}
                        aria-label={(ru ? "Открыть " : "Preview ") + item.name}
                        className="block w-full cursor-zoom-in text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent)]">
                        <StudioThumbnail item={item} ru={ru} />
                      </button>
                      <div className="space-y-2 border-t border-[var(--border)] p-3">
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <span className="font-medium text-[var(--text)]">{resultLabels[item.result_type ?? "legacy"]}</span>
                          {output?.out_size && (
                            <span className="shrink-0 tabular-nums text-[var(--muted)]">{output.out_size.join(" × ")}</span>
                          )}
                        </div>
                        <p title={item.name} className="truncate text-xs text-[var(--muted)]">{item.name}</p>
                        <div className="flex min-h-8 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--text-2)]">
                          <a href={mediaHref(item.url)} download={item.name}
                            aria-label={(ru ? "Скачать " : "Download ") + item.name}
                            className="inline-flex items-center gap-1.5 hover:text-[var(--text)]">
                            <Download aria-hidden="true" className="h-4 w-4" /> {ru ? "Скачать" : "Download"}
                          </a>
                          {item.kind === "image" && (
                            <>
                              <button type="button" onClick={() => addGalleryToStudio(item)} className="hover:text-[var(--text)]">
                                {ru ? "В Студию 2K" : "To Studio 2K"}
                              </button>
                              <button type="button" onClick={() => {
                                setSourceImage(item.url);
                                switchMode("upscale");
                              }} className="hover:text-[var(--text)]">
                                {ru ? "Увеличить" : "Upscale"}
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </section>
        </div>
      </div>

      {previewItem && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <button
            type="button"
            tabIndex={-1}
            aria-label={ru ? "Закрыть предпросмотр" : "Close preview"}
            onClick={() => setPreviewItem(null)}
            className="absolute inset-0 cursor-default bg-black/80 backdrop-blur-xs"
          />
          <div
            ref={previewDialogRef}
            role="dialog"
            aria-modal="true"
            aria-label={previewItem.name}
            className="relative z-10 flex max-h-[92vh] max-w-[92vw] flex-col overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--surface)] shadow-2xl"
          >
            <div className="flex items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-2.5 text-xs">
              <span className="truncate font-mono text-[var(--text)]">{previewItem.name}</span>
              <div className="flex shrink-0 items-center gap-2">
                <a
                  href={mediaHref(previewItem.url)}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text)] hover:border-[var(--accent)]"
                >
                  <Eye className="h-3.5 w-3.5" />
                  <span>{ru ? "Открыть" : "Open"}</span>
                </a>
                <a
                  href={mediaHref(previewItem.url)}
                  download={previewItem.name}
                  className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 py-1 font-medium text-[var(--on-accent)] hover:bg-[var(--accent-hover)]"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>{ru ? "Скачать" : "Download"}</span>
                </a>
                <button
                  type="button"
                  onClick={() => setPreviewItem(null)}
                  aria-label={ru ? "Закрыть" : "Close"}
                  className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-lg p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <div className="overflow-auto bg-[var(--surface-2)] p-2">
              {previewItem.kind === "video" ? (
                <video src={mediaHref(previewItem.url)} controls playsInline
                  className="max-h-[80vh] max-w-[88vw] object-contain" />
              ) : (
                <img src={mediaHref(previewItem.url)} alt={previewItem.name}
                  className="max-h-[80vh] max-w-[88vw] object-contain" />
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
