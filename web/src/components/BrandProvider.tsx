"use client";

import React, { createContext, useContext, useEffect, useState } from "react";

export interface BrandConfig {
  brandName: string;
  agentNameRu: string;
  agentNameEn: string;
  agentNameDativeRu: string;
  agentGenderRu: "m" | "f";
  logoBadge: string;
  heroSubtitleRu: string;
  heroSubtitleEn: string;
}

export const DEFAULT_BRAND: BrandConfig = {
  brandName: "Miyori Studio",
  agentNameRu: "Miyori",
  agentNameEn: "Miyori",
  agentNameDativeRu: "Miyori",
  agentGenderRu: "f",
  logoBadge: "",
  heroSubtitleRu: "",
  heroSubtitleEn: "",
};

const BrandContext = createContext<BrandConfig>(DEFAULT_BRAND);

export function useBrand(): BrandConfig {
  return useContext(BrandContext);
}

export function BrandMark({ size = "sm" }: { size?: "sm" | "md" }) {
  const brand = useBrand();
  const dim = size === "md" ? "h-9 w-9 rounded-xl text-xs" : "h-6 w-6 rounded-md text-[10px]";
  if (brand.logoBadge) {
    return (
      <span
        className={`inline-flex shrink-0 items-center justify-center bg-[var(--accent)] font-mono font-bold tracking-tight text-[var(--on-accent)] shadow-sm select-none ${dim}`}
        aria-hidden="true"
      >
        {brand.logoBadge}
      </span>
    );
  }
  return (
    <img
      src="/icon.svg"
      alt={brand.brandName}
      className={size === "md" ? "h-9 w-9 rounded-xl shadow-sm" : "h-6 w-6 rounded-md"}
    />
  );
}

export function BrandProvider({
  initialBrand,
  children,
}: {
  initialBrand?: Partial<BrandConfig>;
  children: React.ReactNode;
}) {
  const [brand, setBrand] = useState<BrandConfig>({
    ...DEFAULT_BRAND,
    ...initialBrand,
  });

  useEffect(() => {
    if (typeof document !== "undefined" && brand.brandName) {
      document.title = brand.brandName;
    }
  }, [brand.brandName]);

  useEffect(() => {
    let active = true;
    fetch("/agent/api/brand", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!active || !d || typeof d !== "object") return;
        setBrand((prev) => ({
          brandName: String(d.brand_name || prev.brandName),
          agentNameRu: String(d.agent_name_ru || prev.agentNameRu),
          agentNameEn: String(d.agent_name_en || prev.agentNameEn),
          agentNameDativeRu: String(d.agent_name_dative_ru || prev.agentNameDativeRu),
          agentGenderRu: d.agent_gender_ru === "m" ? "m" : "f",
          logoBadge: String(d.logo_badge || prev.logoBadge || ""),
          heroSubtitleRu: String(d.hero_subtitle_ru || prev.heroSubtitleRu || ""),
          heroSubtitleEn: String(d.hero_subtitle_en || prev.heroSubtitleEn || ""),
        }));
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  return <BrandContext.Provider value={brand}>{children}</BrandContext.Provider>;
}
