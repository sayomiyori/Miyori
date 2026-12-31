"use client";

import dynamic from "next/dynamic";

export const DynamicMorphOrb = dynamic(
  () => import("./HoloProgressBar").then((m) => m.MorphOrb),
  { ssr: false },
);

export const DynamicHoloProgressBar = dynamic(
  () => import("./HoloProgressBar").then((m) => m.HoloProgressBar),
  { ssr: false },
);
