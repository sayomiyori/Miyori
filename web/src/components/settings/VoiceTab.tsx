"use client";

import React, { useEffect, useState } from "react";
import { Volume2 } from "lucide-react";
import { toast } from "sonner";
import { useShallow } from "zustand/react/shallow";
import { useBrand } from "@/components/BrandProvider";
import { usePrefsStore } from "@/store/prefs";

export function VoiceTab() {
  const brand = useBrand();
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      sttAutoSend: s.sttAutoSend,
      ttsEnabled: s.ttsEnabled,
      ttsVoice: s.ttsVoice,
      ttsRate: s.ttsRate,
      setPref: s.setPref,
    })),
  );
  const ru = prefs.lang !== "en";
  const [voices, setVoices] = useState<{ name: string; lang: string }[]>([]);

  useEffect(() => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    const updateVoices = () => {
      const list = window.speechSynthesis.getVoices().map((v) => ({ name: v.name, lang: v.lang }));
      if (list.length > 0) setVoices(list);
    };
    updateVoices();
    window.speechSynthesis.addEventListener?.("voiceschanged", updateVoices);
    return () => {
      window.speechSynthesis.removeEventListener?.("voiceschanged", updateVoices);
    };
  }, []);

  const playTestChime = () => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      toast.error(ru ? "Озвучивание не поддерживается браузером" : "Voice synthesis is not supported in this browser");
      return;
    }
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(
      ru ? `Привет! Голосовое озвучивание ${brand.brandName} настроено.` : `Hello! ${brand.brandName} voice output is ready.`,
    );
    u.lang = ru ? "ru-RU" : "en-US";
    u.rate = prefs.ttsRate || 1;
    const matchVoice = window.speechSynthesis.getVoices().find((v) => v.name === prefs.ttsVoice);
    if (matchVoice) u.voice = matchVoice;
    window.speechSynthesis.speak(u);
  };

  return (
    <div className="space-y-4">
      <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 text-xs">
        <div className="text-xs font-medium text-[var(--muted)]">
          {ru ? "Голосовой ввод (STT) и Озвучивание (TTS)" : "Voice Dictation (STT) & Speech Output (TTS)"}
        </div>

        <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
          <span>{ru ? "Автоматически отправлять запрос после завершения диктовки" : "Auto-send immediately after dictation ends"}</span>
          <input type="checkbox" checked={prefs.sttAutoSend} onChange={(e) => prefs.setPref("sttAutoSend", e.target.checked)} className="accent-[var(--accent)]" />
        </label>

        <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
          <span>{ru ? "Показывать кнопку озвучки под ответами" : "Show Read Aloud button on assistant replies"}</span>
          <input type="checkbox" checked={prefs.ttsEnabled} onChange={(e) => prefs.setPref("ttsEnabled", e.target.checked)} className="accent-[var(--accent)]" />
        </label>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-[11px] text-[var(--muted)]">
              {ru ? "Системный голос" : "System Voice"}
            </label>
            <select
              aria-label={ru ? "Системный голос" : "System Voice"}
              value={prefs.ttsVoice}
              onChange={(e) => prefs.setPref("ttsVoice", e.target.value)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2.5 py-2 text-xs"
            >
              <option value="">{ru ? "По умолчанию (авто RU/EN)" : "System default"}</option>
              {voices.map((v) => (
                <option key={`${v.name}-${v.lang}`} value={v.name}>
                  {v.name} ({v.lang})
                </option>
              ))}
            </select>
          </div>
          <div>
            <div className="flex justify-between text-[11px] text-[var(--muted)]">
              <span>{ru ? "Скорость речи" : "Speech rate"}</span>
              <span className="font-mono text-[var(--accent)]">{prefs.ttsRate.toFixed(1)}x</span>
            </div>
            <input
              aria-label={ru ? "Скорость речи" : "Speech rate"}
              type="range"
              min={0.7}
              max={1.6}
              step={0.1}
              value={prefs.ttsRate}
              onChange={(e) => prefs.setPref("ttsRate", Number(e.target.value))}
              className="mt-2.5 w-full accent-[var(--accent)]"
            />
          </div>
        </div>

        <div className="flex justify-end">
          <button
            type="button"
            onClick={playTestChime}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--accent)]"
          >
            <Volume2 className="h-3.5 w-3.5" />
            <span>{ru ? "Проверить голос" : "Test Voice"}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
