"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, ChevronUp, Loader2 } from "lucide-react";
import { catalogStageLabel, humanToolName } from "@/lib/i18n";
import type { UiChatMessage, UiLang } from "@/lib/types";
import { useBrand, type BrandConfig } from "./BrandProvider";

export interface HoloReaction {
  impulseTick?: number;
  attentive?: boolean;
  listening?: boolean;
  attracting?: boolean;
  aimOffset?: { x: number; y: number } | null;
}

export interface HoloSphereMetrics {
  cx: number;
  cy: number;
  r: number;
  vw: number;
  vh: number;
}

interface HoloProgressBarProps {
  activeMsg?: UiChatMessage | null;
  lang: UiLang;
  isRunning: boolean;
  embedded?: boolean;
  hideWhenIdle?: boolean;
  pendingApprovalsCount?: number;
  orbSlotRef?: React.Ref<HTMLDivElement>;
  orbHidden?: boolean;
  reaction?: HoloReaction;
}

export type OrbMode =
  | "idle"
  | "listening"
  | "connecting"
  | "solving"
  | "searching"
  | "working"
  | "composing"
  | "breathing"
  | "complete"
  | "stopped"
  | "error";

export type OrbVariant = "compact" | "standard" | "hero";

interface OrbSeed {
  fx: number;
  fy: number;
  fz: number;
  fth: number;
  layer: 0 | 1 | 2 | 3;
  row: number;
  col: number;
  latPhi: number;
  latTh: number;
  h1: number;
  h2: number;
  h3: number;
  nodePhi: number;
  nodeTh: number;
}

interface ParticleState {
  x: number;
  y: number;
  z: number;
  a: number;
  r: number;
  layer: 0 | 1 | 2 | 3;
}

interface OrbDynamicState {
  greet: number;
  ripple: number;
  attracting: number;
  attentive: number;
}

function buildOrbSeeds(count: number, includeWideField = false): OrbSeed[] {
  const out: OrbSeed[] = [];
  const ga = Math.PI * (3 - Math.sqrt(5));
  const rings = count > 600 ? 22 : count > 240 ? 14 : 9;
  const perRing = Math.max(8, Math.ceil(count / rings));
  const nodeCount = count > 600 ? 56 : count > 240 ? 38 : 26;
  for (let i = 0; i < count; i++) {
    const fy = 1 - ((i + 0.5) / count) * 2;
    const fr = Math.sqrt(Math.max(0, 1 - fy * fy));
    const fth = ga * i;
    const row = Math.floor(i / perRing);
    const col = i % perRing;
    const latPhi = ((row + 0.8) / (rings + 0.6)) * Math.PI;
    const latTh = (col / perRing) * Math.PI * 2;
    const h1 = ((i * 37 + 13) % 97) / 97;
    const h2 = ((i * 53 + 29) % 89) / 89;
    const h3 = ((i * 71 + 7) % 83) / 83;
    const mod = i % 19;
    let layer: 0 | 1 | 2 | 3 = 1;
    if (mod === 0 || mod === 6 || mod === 13) layer = 0;
    else if (mod === 4 || mod === 11) layer = 2;
    else if (includeWideField && (mod === 2 || mod === 9 || mod === 16)) layer = 3;
    const nIdx = i % nodeCount;
    out.push({
      fx: Math.cos(fth) * fr,
      fy,
      fz: Math.sin(fth) * fr,
      fth,
      layer,
      row,
      col,
      latPhi,
      latTh,
      h1,
      h2,
      h3,
      nodePhi: Math.acos(1 - (2 * (nIdx + 0.5)) / nodeCount),
      nodeTh: Math.PI * (1 + Math.sqrt(5)) * nIdx,
    });
  }
  return out;
}

const ORB_SEEDS_STD = buildOrbSeeds(160, false);
const ORB_SEEDS_HERO = buildOrbSeeds(460, false);
const ORB_SEEDS_STAGE = buildOrbSeeds(920, true);

const ORB_SEARCH_RE =
  /search|read|view|grep|find|list|glob|browse|inspect|resource|fetch|web|doc|wiki|drive|outline|symbol|lookup|query|onec|ctx_search|auto_review/i;
const ORB_CONNECT_RE = /subagent|swarm|agent|message|mcp|connect|sync|remote|ssh|device|quota|account|auth|login/i;

function rot3(x: number, y: number, z: number, ax: number, ay: number): [number, number, number] {
  const ca = Math.cos(ay);
  const sa = Math.sin(ay);
  const x1 = x * ca + z * sa;
  const z1 = -x * sa + z * ca;
  const cb = Math.cos(ax);
  const sb = Math.sin(ax);
  const y2 = y * cb - z1 * sb;
  const z2 = y * sb + z1 * cb;
  return [x1, y2, z2];
}

function curl3(x: number, y: number, z: number, t: number): [number, number, number] {
  const s = 2.35;
  const px = x * s + t * 0.42;
  const py = y * s - t * 0.34;
  const pz = z * s + t * 0.28;
  const cx = Math.sin(py) * Math.cos(pz) - Math.cos(pz) * Math.sin(px);
  const cy = Math.sin(pz) * Math.cos(px) - Math.cos(px) * Math.sin(py);
  const cz = Math.sin(px) * Math.cos(py) - Math.cos(py) * Math.sin(pz);
  return [cx * 0.5, cy * 0.5, cz * 0.5];
}

function orbParticleTarget(
  mode: OrbMode,
  s: OrbSeed,
  i: number,
  total: number,
  t: number,
  dyn: OrbDynamicState,
): ParticleState {
  let x = 0;
  let y = 0;
  let z = 0;
  let a = 0.6;
  let r = 0.7;

  if (mode === "complete" || mode === "stopped" || mode === "error") {
    const stride = total > 600 ? 7 : total > 240 ? 5 : 3;
    const ang = (i / total) * Math.PI * 2 - Math.PI / 2;
    const jitter = mode === "error" ? (((i * 3) % 5) - 2) * 0.045 : 0;
    const visible = i % stride === 0;
    const rad = (s.layer === 0 ? 0.54 : 1.0) + jitter;
    [x, y, z] = rot3(Math.cos(ang) * rad, Math.sin(ang) * rad, 0, 0.12, -0.08);
    a = visible ? (mode === "stopped" ? 0.5 : 0.78) : 0;
    r = visible ? 0.76 : 0.4;
    return { x, y, z, a, r, layer: s.layer };
  }

  if (mode === "breathing") {
    const b = Math.sin(t * 2.1);
    const outer = s.layer !== 0;
    const ang = (i / total) * Math.PI * 2 + (outer ? t * 0.25 : -t * 0.35);
    const rad = outer ? 0.96 + b * 0.07 : 0.54 - b * 0.05;
    const stride = total > 240 ? 3 : 2;
    const visible = i % stride === 0;
    [x, y, z] = rot3(
      Math.cos(ang) * rad,
      Math.sin(ang) * rad,
      Math.sin(ang * 2) * 0.08,
      0.14,
      Math.sin(t * 0.5) * 0.14,
    );
    a = visible ? (outer ? 0.84 : 0.48) : 0;
    r = outer ? 0.74 : 0.58;
  } else if (mode === "listening") {
    const baseRad = s.layer === 0 ? 0.45 : s.layer === 2 ? 1.12 : 0.94;
    const wave =
      Math.sin(s.fy * 7.5 - t * 7.2) * 0.11 +
      Math.cos(s.fth * 3 + t * 4.8) * 0.065;
    const [cx, cy, cz] = curl3(s.fx, s.fy, s.fz, t * 1.4);
    const rad = baseRad + wave * (s.layer === 0 ? 0.45 : 1);
    const disp = s.layer === 1 ? 0.065 : 0.04;
    [x, y, z] = rot3(
      s.fx * rad + cx * disp,
      s.fy * rad + cy * disp,
      s.fz * rad + cz * disp,
      0.24 + Math.sin(t * 0.7) * 0.1,
      t * 0.42,
    );
    const crest = 0.5 + 0.5 * Math.sin(s.fy * 7.5 - t * 7.2);
    a = (s.layer === 2 ? 0.28 : 0.44) + crest * 0.54;
    r = (s.layer === 0 ? 0.84 : 0.64) + crest * 0.32;
  } else if (mode === "idle") {
    const [cx, cy, cz] = curl3(s.fx, s.fy, s.fz, t * 0.8);
    const baseRad =
      s.layer === 0
        ? 0.34 + s.h2 * 0.2 + Math.sin(t * 1.4 + s.h1 * 6.283) * 0.04
        : s.layer === 2
          ? 1.07 + s.h3 * 0.12 + Math.sin(t * 0.7 + s.h2 * 6.283) * 0.04
          : 0.91 + Math.sin(t * 0.95 + s.h2 * 6.283) * 0.035;
    const curlAmp = s.layer === 0 ? 0.05 : s.layer === 2 ? 0.095 : 0.055;
    const spinRate =
      (s.layer === 0 ? -0.34 : s.layer === 3 ? 0.1 : s.layer === 2 ? 0.18 : 0.24) +
      dyn.attentive * 0.1;
    const tiltDrift = 0.2 + Math.sin(t * 0.32) * 0.09 + dyn.attentive * 0.12;
    [x, y, z] = rot3(
      s.fx * baseRad + cx * curlAmp,
      s.fy * baseRad + cy * curlAmp,
      s.fz * baseRad + cz * curlAmp,
      tiltDrift,
      t * spinRate,
    );
    const shimmer = 0.5 + 0.5 * Math.sin(t * 1.45 + s.h1 * 6.283);
    a =
      s.layer === 0
        ? 0.48 + shimmer * 0.45
        : s.layer === 2
          ? 0.2 + shimmer * 0.36
          : 0.36 + shimmer * 0.54;
    r =
      s.layer === 0
        ? 0.8 + 0.28 * s.h3
        : s.layer === 2
          ? 0.46 + 0.24 * s.h3
          : 0.58 + 0.32 * s.h3;
  } else if (mode === "solving") {
    const lock = Math.sin(t * 0.9);
    const rowDir = s.row % 2 === 0 ? 1 : -1;
    const twist = Math.max(0, lock) * 0.55 * rowDir;
    const th = s.latTh + t * 0.46 * rowDir + twist;
    const sp = Math.sin(s.latPhi);
    const cp = Math.cos(s.latPhi);
    const rad = s.layer === 0 ? 0.5 : s.layer === 2 ? 1.08 : 0.96;
    const [cx, cy, cz] = curl3(s.fx, s.fy, s.fz, t * 1.5);
    [x, y, z] = rot3(
      sp * Math.cos(th) * rad + cx * 0.05,
      cp * rad + cy * 0.05,
      sp * Math.sin(th) * rad + cz * 0.05,
      0.32,
      t * 0.42,
    );
    a = s.layer === 2 ? 0.38 : 0.84;
    r = s.layer === 0 ? 0.84 : 0.7;
  } else if (mode === "searching") {
    const rad = s.layer === 0 ? 0.48 : s.layer === 2 ? 1.09 : 0.97;
    [x, y, z] = rot3(s.fx * rad, s.fy * rad, s.fz * rad, 0.26, t * 0.56);
    const scan = (t * 2.3) % (Math.PI * 2);
    const ang = (Math.atan2(x, z) + Math.PI * 2) % (Math.PI * 2);
    let diff = Math.abs(ang - scan);
    if (diff > Math.PI) diff = Math.PI * 2 - diff;
    const beam = Math.max(0, 1 - diff / 0.55);
    a = (s.layer === 2 ? 0.2 : 0.34) + beam * 0.65;
    r = 0.58 + beam * 0.45;
  } else if (mode === "composing") {
    const cols = total > 240 ? 28 : 16;
    const rows = Math.max(6, Math.ceil(total / cols));
    const col = i % cols;
    const row = Math.floor(i / cols);
    const u = (col / cols) * Math.PI * 2 + t * 0.44;
    const v = ((row + 0.6) / (rows + 0.4)) * Math.PI;
    const sp = Math.sin(v);
    const cp = Math.cos(v);
    const ripple = Math.sin(u * 2 - t * 3.0 + row * 0.55) * 0.1 * sp;
    const baseR = s.layer === 0 ? 0.5 : 0.96;
    const rad = baseR + ripple;
    [x, y, z] = rot3(sp * Math.cos(u) * rad, cp * rad, sp * Math.sin(u) * rad, 0.26, t * 0.34);
    const crest = 0.5 + 0.5 * Math.sin(u * 2 - t * 3.0 + row * 0.55);
    a = 0.32 + crest * 0.66;
    r = 0.6 + crest * 0.32;
  } else if (mode === "working") {
    const phi0 = Math.acos(Math.max(-1, Math.min(1, s.fy)));
    const flow = t * (0.95 + 0.55 * Math.sin(phi0 * 2 - t * 1.2));
    const th = s.fth + flow;
    const phi = Math.max(0.14, Math.min(Math.PI - 0.14, phi0 + Math.sin(t * 1.7 + s.h1 * 6.283) * 0.16));
    const sp = Math.sin(phi);
    const cp = Math.cos(phi);
    const baseR = s.layer === 0 ? 0.5 : s.layer === 2 ? 1.07 : 0.95;
    const rad = baseR + 0.06 * Math.sin(t * 2.4 + s.h2 * 6.283);
    [x, y, z] = rot3(sp * Math.cos(th) * rad, cp * rad, sp * Math.sin(th) * rad, 0.24, t * 0.48);
    const pulse = 0.5 + 0.5 * Math.sin(t * 3.2 + s.h3 * 6.283);
    a = 0.34 + pulse * 0.62;
    r = 0.58 + pulse * 0.34;
  } else {
    const nodeLimit = total > 600 ? 56 : total > 240 ? 38 : 26;
    if (i < nodeLimit) {
      const phi = s.nodePhi + Math.sin(t * (0.24 + s.h1 * 0.3) + s.h2 * 6.283) * 0.22;
      const th = s.nodeTh + t * (0.28 + s.h3 * 0.26);
      [x, y, z] = rot3(Math.sin(phi) * Math.cos(th), Math.cos(phi), Math.sin(phi) * Math.sin(th), 0.22, t * 0.24);
      a = 0.94;
      r = 0.88;
    } else {
      const rad = s.layer === 0 ? 0.48 : 0.95;
      [x, y, z] = rot3(s.fx * rad, s.fy * rad, s.fz * rad, 0.22, t * 0.26);
      a = 0.24;
      r = 0.52;
    }
  }

  // Wide-field spatial hologram star-dust filling left & right screen wings
  if (s.layer === 3) {
    const spreadBase = 1.32 + s.h1 * 1.45;
    const pullFactor = 1 - dyn.attracting * 0.38;
    const spread = spreadBase * pullFactor;
    x *= spread * 1.48;
    y *= spread * 0.82;
    z *= spread;
    a *= 0.66;
    r = 0.45 + 0.32 * s.h3;
  }

  // Greeting spiral inflow on arrival
  if (dyn.greet > 0.005) {
    const expand = 1 + dyn.greet * (0.68 + s.h2 * 0.38);
    const twist = dyn.greet * (2.5 + s.fy * 1.4);
    const [gx, gy, gz] = rot3(x * expand, y * expand, z * expand, dyn.greet * 0.32, twist);
    x = gx;
    y = gy;
    z = gz;
    a = a * (1 - dyn.greet * 0.32) + dyn.greet * 0.25;
  }

  // File-drop / upload magnetic vortex pull
  if (dyn.attracting > 0.01 && s.layer !== 3) {
    const pull = 1 - dyn.attracting * (s.layer === 2 ? 0.28 : 0.16);
    const swirl = dyn.attracting * (1.2 - s.fy * 0.5);
    [x, y, z] = rot3(x * pull, y * pull, z * pull, 0.1 * dyn.attracting, swirl);
    a = Math.min(1, a + dyn.attracting * 0.24);
    r += dyn.attracting * 0.14;
  }

  // Keystroke / click spherical wavefront across latitude
  if (dyn.ripple > 0.008) {
    const front = 1 - dyn.ripple * 2;
    const band = Math.max(0, 1 - Math.abs(s.fy - front) / 0.42) * dyn.ripple;
    const push = 1 + band * 0.13;
    x *= push;
    y *= push;
    z *= push;
    a = Math.min(1, a + band * 0.45);
    r += band * 0.26;
  }

  return { x, y, z, a, r, layer: s.layer };
}

function parseCssColorRgb(raw: string, fallback: [number, number, number]): [number, number, number] {
  const s = raw.trim();
  if (s.startsWith("#")) {
    const hex = s.slice(1);
    if (hex.length === 3) {
      return [parseInt(hex[0] + hex[0], 16), parseInt(hex[1] + hex[1], 16), parseInt(hex[2] + hex[2], 16)];
    }
    if (hex.length >= 6) {
      return [parseInt(hex.slice(0, 2), 16), parseInt(hex.slice(2, 4), 16), parseInt(hex.slice(4, 6), 16)];
    }
  }
  const m = s.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/i);
  if (m) return [Number(m[1]), Number(m[2]), Number(m[3])];
  return fallback;
}

interface OrbThemePalette {
  isDark: boolean;
  mono: [number, number, number];
  accent: [number, number, number];
  ok: [number, number, number];
  warn: [number, number, number];
  danger: [number, number, number];
}

function drawGyroRing(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  unitRadius: number,
  fov: number,
  tiltX: number,
  tiltY: number,
  inclX: number,
  inclY: number,
  rgb: [number, number, number],
  baseAlpha: number,
  lineWidth: number,
  sparkAngle: number | null,
) {
  const segs = 56;
  const rgba = (a: number) => `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;
  ctx.save();
  ctx.lineCap = "round";
  for (let i = 0; i < segs; i++) {
    const a0 = (i / segs) * Math.PI * 2;
    const a1 = ((i + 1) / segs) * Math.PI * 2;
    const [x0i, y0i, z0i] = rot3(Math.cos(a0) * unitRadius, Math.sin(a0) * unitRadius, 0, inclX, inclY);
    const [x1i, y1i, z1i] = rot3(Math.cos(a1) * unitRadius, Math.sin(a1) * unitRadius, 0, inclX, inclY);
    const [x0, y0, z0] = tiltX || tiltY ? rot3(x0i, y0i, z0i, tiltX, tiltY) : [x0i, y0i, z0i];
    const [x1, y1, z1] = tiltX || tiltY ? rot3(x1i, y1i, z1i, tiltX, tiltY) : [x1i, y1i, z1i];
    const s0 = fov / (fov - z0);
    const s1 = fov / (fov - z1);
    const depth = ((z0 + z1) * 0.5 + unitRadius) / (2 * unitRadius);
    ctx.strokeStyle = rgba(baseAlpha * (0.16 + 0.84 * Math.max(0, Math.min(1, depth))));
    ctx.lineWidth = Math.max(0.45, lineWidth * ((s0 + s1) * 0.5));
    ctx.beginPath();
    ctx.moveTo(cx + x0 * R * s0, cy + y0 * R * s0);
    ctx.lineTo(cx + x1 * R * s1, cy + y1 * R * s1);
    ctx.stroke();
  }
  if (sparkAngle !== null) {
    const [xi, yi, zi] = rot3(Math.cos(sparkAngle) * unitRadius, Math.sin(sparkAngle) * unitRadius, 0, inclX, inclY);
    const [x, y, z] = tiltX || tiltY ? rot3(xi, yi, zi, tiltX, tiltY) : [xi, yi, zi];
    const s = fov / (fov - z);
    const sx = cx + x * R * s;
    const sy = cy + y * R * s;
    ctx.fillStyle = rgba(Math.min(1, baseAlpha * 2.1));
    ctx.beginPath();
    ctx.arc(sx, sy, Math.max(1.0, lineWidth * 2.1 * s), 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

function drawMorphOrb(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  centerYRatio: number,
  fullStage: boolean,
  mode: OrbMode,
  variant: OrbVariant,
  particles: ParticleState[],
  channels: { edge: number; check: number; stop: number; err: number },
  t: number,
  palette: OrbThemePalette,
  tiltX: number,
  tiltY: number,
  hoverProx = 0,
  idleEdgeBoost = 0,
  pulse = 0,
  ripple = 0,
  attentive = 0,
  localPtr: { x: number; y: number; active: boolean },
  sphereMetricsRef?: React.MutableRefObject<HoloSphereMetrics | null>,
) {
  const { isDark, mono, accent, ok, warn, danger } = palette;
  const cx = width * 0.5;
  const cy = height * centerYRatio;
  const minDim = Math.min(width, height);
  const R = fullStage
    ? Math.min(width * 0.38, height * (width < 640 ? 0.34 : 0.42)) *
      (1 + 0.04 * hoverProx + 0.025 * attentive)
    : minDim * ((variant === "hero" ? 0.34 : 0.36) + 0.025 * hoverProx + 0.015 * attentive);

  if (sphereMetricsRef) {
    sphereMetricsRef.current = { cx, cy, r: R, vw: width, vh: height };
  }

  const fov = 3.4;
  const isDetail = fullStage || variant === "hero";
  const dotUnit = isDetail
    ? Math.min(2.65, Math.max(1.15, R / 120))
    : minDim / 44;
  const lineUnit = isDetail
    ? Math.min(1.15, Math.max(0.55, R / 260))
    : dotUnit * 0.5;

  const rgba = (rgb: number[], a: number) =>
    `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;

  const focusRgb =
    mode === "complete" ? ok : mode === "error" ? danger : mode === "breathing" ? warn : accent;
  const isActive =
    mode === "listening" ||
    mode === "solving" ||
    mode === "searching" ||
    mode === "working" ||
    mode === "composing" ||
    mode === "connecting" ||
    mode === "breathing";

  ctx.clearRect(0, 0, width, height);

  // Subtle depth-lit inner core glow + wide ambient room bloom on fullStage
  const coreCx = cx + tiltY * R * 0.16;
  const coreCy = cy - tiltX * R * 0.16;
  const boost = (isActive ? 0.05 : 0) + hoverProx * 0.04 + ripple * 0.06 + attentive * 0.03;
  const coreAlpha = isDark
    ? (fullStage ? 0.13 : variant === "hero" ? 0.14 : 0.11) + boost
    : (fullStage ? 0.05 : variant === "hero" ? 0.06 : 0.05) + boost * 0.6;
  const glowRadius = fullStage ? R * 1.15 : R * 0.9;
  const coreGrad = ctx.createRadialGradient(coreCx, coreCy, R * 0.02, cx, cy, glowRadius);
  coreGrad.addColorStop(0, rgba(focusRgb, coreAlpha));
  coreGrad.addColorStop(0.5, rgba(focusRgb, coreAlpha * 0.3));
  coreGrad.addColorStop(1, rgba(focusRgb, 0));
  ctx.fillStyle = coreGrad;
  ctx.beginPath();
  ctx.arc(cx, cy, glowRadius, 0, Math.PI * 2);
  ctx.fill();

  // Soft expanding tap/click ripple ring
  if (pulse > 0.02) {
    const waveR = R * (0.82 + (1 - pulse) * 0.44);
    ctx.strokeStyle = rgba(focusRgb, pulse * (isDark ? 0.48 : 0.38));
    ctx.lineWidth = Math.max(0.9, lineUnit * 1.6 * pulse);
    ctx.beginPath();
    ctx.arc(cx, cy, waveR, 0, Math.PI * 2);
    ctx.stroke();
  }

  // Delicate internal/equatorial energy orbits during active work or Hero/FullStage spotlight
  if (isActive || isDetail) {
    const ringAlpha =
      (fullStage ? 0.2 : variant === "hero" ? 0.22 : 0.28) +
      (isActive ? 0.18 : 0) +
      hoverProx * 0.14;
    const ringSpeed = isActive ? 1.35 : 0.42;
    drawGyroRing(
      ctx,
      cx,
      cy,
      R,
      1.04,
      fov,
      tiltX * 0.85,
      tiltY * 0.85,
      0.42 + Math.sin(t * 0.38) * 0.14,
      t * 0.22,
      focusRgb,
      ringAlpha * (isDark ? 0.85 : 0.65),
      Math.max(0.55, lineUnit * 1.05),
      t * ringSpeed,
    );
    if (isActive || fullStage) {
      drawGyroRing(
        ctx,
        cx,
        cy,
        R,
        0.98,
        fov,
        tiltX * 0.65,
        tiltY * 0.65,
        -0.88 + Math.cos(t * 0.28) * 0.12,
        -t * 0.18,
        accent,
        ringAlpha * (fullStage && !isActive ? 0.38 : 0.48),
        Math.max(0.45, lineUnit * 0.8),
        isDetail ? -t * (ringSpeed * 0.75) + 2.1 : null,
      );
    }
  }

  const projected = particles.map((p, i) => {
    const [rx, ry, rz] = tiltX || tiltY ? rot3(p.x, p.y, p.z, tiltX, tiltY) : [p.x, p.y, p.z];
    const zClamped = Math.min(fov - 0.55, rz);
    const s = fov / (fov - zClamped);
    let sx = cx + rx * R * s;
    let sy = cy + ry * R * s;
    let proxBoost = 0;

    // Tactile magnetic cursor ripple on front-facing particles & ambient wide field
    if (localPtr.active && hoverProx > 0.04 && (zClamped > -0.25 || p.layer === 3)) {
      const dx = sx - localPtr.x;
      const dy = sy - localPtr.y;
      const d = Math.hypot(dx, dy);
      const radiusPx = fullStage ? Math.max(120, R * 0.44) : R * 0.58;
      if (d < radiusPx && d > 0.5) {
        const push = (1 - d / radiusPx) * hoverProx;
        sx += (dx / d) * push * Math.min(34, R * 0.085);
        sy += (dy / d) * push * Math.min(34, R * 0.085);
        proxBoost = push;
      }
    }

    const depthNorm = Math.max(0, Math.min(1, (zClamped + 1.4) / 2.8));
    return { sx, sy, z: zClamped, s, d: depthNorm, a: p.a, r: p.r, layer: p.layer, proxBoost, i };
  });

  // Geodesic neural synaptic threads across front surface nodes
  const baselineIdleEdge = fullStage ? 0.26 : variant === "hero" ? 0.24 : 0.18;
  const edgeStrength = Math.max(
    channels.edge,
    idleEdgeBoost,
    mode === "idle" ? baselineIdleEdge : isActive ? 0.3 : 0.12,
  );
  if (edgeStrength > 0.01) {
    ctx.lineWidth = Math.max(0.45, lineUnit * 0.85);
    const useConnectingNodes = channels.edge > 0.2;
    const count = particles.length;
    const desiredNodes = fullStage ? 56 : count > 240 ? 38 : 26;
    const step = Math.max(4, Math.floor(count / desiredNodes));
    const nodeIndices = useConnectingNodes
      ? Array.from({ length: Math.min(desiredNodes, count) }, (_, idx) => idx)
      : Array.from({ length: Math.floor(count / step) }, (_, idx) => idx * step).filter(
          (idx) => idx < count && particles[idx].layer !== 3,
        );
    const maxEdgeDist = useConnectingNodes ? 0.94 : fullStage ? 0.54 : 0.66;
    const activeEdges: [typeof projected[number], typeof projected[number]][] = [];
    for (let ii = 0; ii < nodeIndices.length; ii++) {
      const i = nodeIndices[ii];
      const a0 = particles[i];
      const pa = projected[i];
      if (!useConnectingNodes && pa.z < -0.22) continue;
      for (let jj = ii + 1; jj < nodeIndices.length; jj++) {
        const j = nodeIndices[jj];
        const b0 = particles[j];
        const dist = Math.hypot(a0.x - b0.x, a0.y - b0.y, a0.z - b0.z);
        if (dist < maxEdgeDist) {
          const pb = projected[j];
          const fade = (1 - dist / maxEdgeDist) * (0.2 + 0.8 * ((pa.d + pb.d) * 0.5)) * edgeStrength;
          ctx.strokeStyle = rgba(focusRgb, fade * (isDark ? 0.44 : 0.34));
          ctx.beginPath();
          ctx.moveTo(pa.sx, pa.sy);
          ctx.lineTo(pb.sx, pb.sy);
          ctx.stroke();
          if (activeEdges.length < (fullStage ? 12 : variant === "hero" ? 8 : 4) && fade > 0.09) {
            activeEdges.push([pa, pb]);
          }
        }
      }
    }
    for (let k = 0; k < activeEdges.length; k++) {
      const [pa, pb] = activeEdges[k];
      const u = (t * 0.85 + k * 0.23) % 1;
      ctx.fillStyle = rgba(focusRgb, 0.9 * edgeStrength);
      ctx.beginPath();
      ctx.arc(
        pa.sx + (pb.sx - pa.sx) * u,
        pa.sy + (pb.sy - pa.sy) * u,
        Math.max(0.7, dotUnit * 0.9),
        0,
        Math.PI * 2,
      );
      ctx.fill();
    }
  }

  projected.sort((a, b) => a.z - b.z);
  const compactScale = isDetail ? 1 : variant === "compact" ? 1.04 : 0.92;
  for (const p of projected) {
    if (p.a < 0.015) continue;
    if (p.sx < -8 || p.sx > width + 8 || p.sy < -8 || p.sy > height + 8) continue;
    const depthAlpha = Math.min(1, (p.a + p.proxBoost * 0.35) * (0.2 + 0.8 * Math.pow(p.d, 1.15)));
    const rgb = p.layer === 0 || p.i % 4 === 0 || p.proxBoost > 0.35 ? focusRgb : mono;
    const layerScale = p.layer === 3 ? 0.72 : 1;
    ctx.fillStyle = rgba(rgb, depthAlpha * (isDark ? 0.96 : 0.88));
    ctx.beginPath();
    ctx.arc(
      p.sx,
      p.sy,
      Math.max(0.55, (p.r + p.proxBoost * 0.3) * dotUnit * compactScale * layerScale * p.s),
      0,
      Math.PI * 2,
    );
    ctx.fill();
  }

  if (channels.check > 0.02 || channels.stop > 0.02 || channels.err > 0.02) {
    const iconBase = R * 2.5;
    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.lineWidth = Math.max(1.65, iconBase * 0.036);
    if (channels.check > 0.02) {
      ctx.strokeStyle = rgba(ok, 0.94 * channels.check);
      ctx.beginPath();
      ctx.moveTo(cx - iconBase * 0.12, cy + iconBase * 0.01);
      ctx.lineTo(cx - iconBase * 0.03, cy + iconBase * 0.1);
      ctx.lineTo(cx + iconBase * 0.13, cy - iconBase * 0.09);
      ctx.stroke();
    }
    if (channels.stop > 0.02) {
      ctx.fillStyle = rgba(mono, 0.68 * channels.stop);
      const sq = iconBase * 0.14;
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(cx - sq / 2, cy - sq / 2, sq, sq, iconBase * 0.03);
      else ctx.rect(cx - sq / 2, cy - sq / 2, sq, sq);
      ctx.fill();
    }
    if (channels.err > 0.02) {
      ctx.strokeStyle = rgba(danger, 0.92 * channels.err);
      ctx.fillStyle = rgba(danger, 0.92 * channels.err);
      ctx.beginPath();
      ctx.moveTo(cx, cy - iconBase * 0.11);
      ctx.lineTo(cx, cy + iconBase * 0.03);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(cx, cy + iconBase * 0.1, Math.max(1.1, iconBase * 0.024), 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }
}

export function MorphOrb({
  mode,
  size = 44,
  variant = "standard",
  fullStage = false,
  centerYRatio = 0.5,
  sphereMetricsRef,
  interactive = true,
  paused = false,
  greetOnMount = false,
  greetKey,
  reaction,
  className = "",
}: {
  mode: OrbMode;
  size?: number;
  variant?: OrbVariant;
  fullStage?: boolean;
  centerYRatio?: number;
  sphereMetricsRef?: React.MutableRefObject<HoloSphereMetrics | null>;
  interactive?: boolean;
  paused?: boolean;
  greetOnMount?: boolean;
  greetKey?: string | number;
  reaction?: HoloReaction;
  className?: string;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const dimsRef = useRef<{ w: number; h: number }>({
    w: fullStage ? 960 : size,
    h: fullStage ? 640 : size,
  });
  const seedTable = fullStage
    ? ORB_SEEDS_STAGE
    : variant === "hero"
      ? ORB_SEEDS_HERO
      : ORB_SEEDS_STD;

  const stateRef = useRef<{
    mode: OrbMode;
    variant: OrbVariant;
    fullStage: boolean;
    centerYRatio: number;
    seeds: OrbSeed[];
    isAnimated: boolean;
    particles: ParticleState[];
    channels: { edge: number; check: number; stop: number; err: number };
    t: number;
    tiltX: number;
    tiltY: number;
    targetX: number;
    targetY: number;
    hoverProx: number;
    targetProx: number;
    spinOffsetX: number;
    spinOffsetY: number;
    spinVelX: number;
    spinVelY: number;
    pulse: number;
    greet: number;
    ripple: number;
    attracting: number;
    targetAttracting: number;
    attentive: number;
    targetAttentive: number;
    aimX: number;
    aimY: number;
    localPtrX: number;
    localPtrY: number;
    hasLocalPtr: boolean;
    lastPtrX: number;
    lastPtrY: number;
    hasPtr: boolean;
    visible: boolean;
    paused: boolean;
    wake: (() => void) | null;
    pauseNow: (() => void) | null;
  } | null>(null);

  if (!stateRef.current) {
    const t0 = 1.2;
    const initGreet = greetOnMount ? 1 : 0;
    const dyn0: OrbDynamicState = {
      greet: initGreet,
      ripple: 0,
      attracting: reaction?.attracting ? 1 : 0,
      attentive: reaction?.attentive ? 1 : 0,
    };
    stateRef.current = {
      mode,
      variant,
      fullStage,
      centerYRatio,
      seeds: seedTable,
      isAnimated: true,
      particles: seedTable.map((seed, i) => orbParticleTarget(mode, seed, i, seedTable.length, t0, dyn0)),
      channels: {
        edge: mode === "connecting" ? 1 : 0,
        check: mode === "complete" ? 1 : 0,
        stop: mode === "stopped" ? 1 : 0,
        err: mode === "error" ? 1 : 0,
      },
      t: t0,
      tiltX: 0,
      tiltY: 0,
      targetX: 0,
      targetY: 0,
      hoverProx: 0,
      targetProx: 0,
      spinOffsetX: 0,
      spinOffsetY: 0,
      spinVelX: 0,
      spinVelY: greetOnMount ? 2.4 : 0,
      pulse: greetOnMount ? 0.9 : 0,
      greet: initGreet,
      ripple: greetOnMount ? 0.85 : 0,
      attracting: reaction?.attracting ? 1 : 0,
      targetAttracting: reaction?.attracting ? 1 : 0,
      attentive: reaction?.attentive ? 1 : 0,
      targetAttentive: reaction?.attentive ? 1 : 0,
      aimX: reaction?.aimOffset?.x ?? 0,
      aimY: reaction?.aimOffset?.y ?? 0,
      localPtrX: 0,
      localPtrY: 0,
      hasLocalPtr: false,
      lastPtrX: 0,
      lastPtrY: 0,
      hasPtr: false,
      visible: true,
      paused,
      wake: null,
      pauseNow: null,
    };
  }

  const isAnimated =
    mode === "listening" ||
    mode === "solving" ||
    mode === "searching" ||
    mode === "working" ||
    mode === "composing" ||
    mode === "connecting" ||
    mode === "breathing" ||
    (fullStage && mode === "idle");
  const prevModeRef = useRef<OrbMode>(mode);
  const prevImpulseRef = useRef<number>(reaction?.impulseTick ?? 0);
  const prevGreetKeyRef = useRef<string | number | undefined>(greetKey);

  stateRef.current.mode = mode;
  stateRef.current.variant = variant;
  stateRef.current.fullStage = fullStage;
  stateRef.current.centerYRatio = centerYRatio;
  stateRef.current.isAnimated = isAnimated;
  stateRef.current.paused = paused;
  stateRef.current.targetAttracting = reaction?.attracting ? 1 : 0;
  stateRef.current.targetAttentive = reaction?.attentive ? 1 : 0;
  stateRef.current.aimX = reaction?.aimOffset?.x ?? 0;
  stateRef.current.aimY = reaction?.aimOffset?.y ?? 0;

  if (stateRef.current.seeds !== seedTable) {
    stateRef.current.seeds = seedTable;
    const dynNow: OrbDynamicState = {
      greet: stateRef.current.greet,
      ripple: stateRef.current.ripple,
      attracting: stateRef.current.attracting,
      attentive: stateRef.current.attentive,
    };
    stateRef.current.particles = seedTable.map((seed, i) =>
      orbParticleTarget(mode, seed, i, seedTable.length, stateRef.current!.t, dynNow),
    );
  }

  useEffect(() => {
    if (prevModeRef.current !== mode && stateRef.current) {
      prevModeRef.current = mode;
      stateRef.current.pulse = 1;
      stateRef.current.ripple = Math.max(stateRef.current.ripple, 0.8);
      stateRef.current.spinVelY = Math.max(-5, Math.min(5, stateRef.current.spinVelY + 1.4));
    }
    if (paused) {
      stateRef.current?.pauseNow?.();
    } else {
      stateRef.current?.wake?.();
    }
  }, [mode, isAnimated, variant, paused]);

  useEffect(() => {
    const tick = reaction?.impulseTick ?? 0;
    if (tick !== prevImpulseRef.current && stateRef.current) {
      prevImpulseRef.current = tick;
      stateRef.current.ripple = 1;
      stateRef.current.spinVelY = Math.max(-5, Math.min(5, stateRef.current.spinVelY + 0.95));
      stateRef.current.wake?.();
    }
  }, [reaction?.impulseTick]);

  useEffect(() => {
    if (reaction?.attracting || reaction?.attentive || reaction?.aimOffset) {
      stateRef.current?.wake?.();
    }
  }, [reaction?.attracting, reaction?.attentive, reaction?.aimOffset]);

  useEffect(() => {
    if (greetOnMount && greetKey !== prevGreetKeyRef.current && stateRef.current) {
      prevGreetKeyRef.current = greetKey;
      stateRef.current.greet = 1;
      stateRef.current.pulse = 0.9;
      stateRef.current.ripple = 0.85;
      stateRef.current.spinVelY = 2.4;
      stateRef.current.wake?.();
    }
  }, [greetOnMount, greetKey]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const wrap = wrapRef.current;
    if (!canvas || !wrap) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let currentDpr = 2;
    const syncCanvasSize = () => {
      const w = fullStage ? Math.max(240, wrap.getBoundingClientRect().width) : size;
      const h = fullStage ? Math.max(240, wrap.getBoundingClientRect().height) : size;
      const dpr = fullStage
        ? Math.min(2, Math.max(1.25, Math.min(window.devicePixelRatio || 1.5, 3200 / Math.max(w, h, 1))))
        : Math.min(size >= 140 ? 2 : 2.5, Math.max(1.5, window.devicePixelRatio || 2));
      currentDpr = dpr;
      dimsRef.current = { w, h };
      const pxW = Math.max(1, Math.round(w * dpr));
      const pxH = Math.max(1, Math.round(h * dpr));
      if (canvas.width !== pxW || canvas.height !== pxH) {
        canvas.width = pxW;
        canvas.height = pxH;
      }
      if (fullStage) {
        canvas.style.width = `${w}px`;
        canvas.style.height = `${h}px`;
      }
    };

    syncCanvasSize();

    const motionMq = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
    let reduced = Boolean(motionMq?.matches);
    let rafId = 0;
    let lastMs = 0;
    let lastStyleMs = -1000;
    let lastFrameMs = 0;
    let cachedPalette: OrbThemePalette = {
      isDark: true,
      mono: [243, 239, 238],
      accent: [201, 104, 102],
      ok: [74, 222, 128],
      warn: [245, 158, 11],
      danger: [248, 113, 113],
    };
    let stopped = false;

    const refreshTheme = (now: number) => {
      if (now - lastStyleMs < 350) return;
      lastStyleMs = now;
      const isDark = document.documentElement.classList.contains("dark");
      const styles = getComputedStyle(document.documentElement);
      cachedPalette = {
        isDark,
        mono: parseCssColorRgb(styles.getPropertyValue("--text"), isDark ? [243, 239, 238] : [27, 23, 23]),
        accent: parseCssColorRgb(styles.getPropertyValue("--accent"), isDark ? [201, 104, 102] : [178, 76, 74]),
        ok: parseCssColorRgb(styles.getPropertyValue("--ok"), isDark ? [74, 222, 128] : [31, 122, 83]),
        warn: parseCssColorRgb(styles.getPropertyValue("--warn"), isDark ? [245, 158, 11] : [166, 105, 20]),
        danger: parseCssColorRgb(styles.getPropertyValue("--danger"), isDark ? [248, 113, 113] : [185, 28, 28]),
      };
    };

    const drawNow = (now = performance.now()) => {
      const st = stateRef.current;
      if (!st) return;
      refreshTheme(now);
      const { w, h } = dimsRef.current;
      const idleEdgeBoost = st.mode === "idle" ? st.hoverProx * 0.44 : 0;
      const idleCalm = st.fullStage && st.mode === "idle" && st.hoverProx < 0.05;
      ctx.save();
      ctx.setTransform(currentDpr, 0, 0, currentDpr, 0, 0);
      ctx.globalAlpha = idleCalm ? 0.72 : 1;
      drawMorphOrb(
        ctx,
        w,
        h,
        st.centerYRatio,
        st.fullStage,
        st.mode,
        st.variant,
        st.particles,
        st.channels,
        st.t,
        cachedPalette,
        st.tiltX + st.spinOffsetX,
        st.tiltY + st.spinOffsetY,
        st.hoverProx,
        idleEdgeBoost,
        st.pulse,
        st.ripple,
        st.attentive,
        { x: st.localPtrX, y: st.localPtrY, active: st.hasLocalPtr },
        sphereMetricsRef,
      );
      ctx.restore();
    };

    const snapToTarget = () => {
      const st = stateRef.current;
      if (!st) return;
      st.greet = 0;
      st.ripple = 0;
      st.pulse = 0;
      const dynZero: OrbDynamicState = { greet: 0, ripple: 0, attracting: 0, attentive: st.attentive };
      const count = st.seeds.length;
      for (let i = 0; i < count; i++) {
        st.particles[i] = orbParticleTarget(st.mode, st.seeds[i], i, count, st.t, dynZero);
      }
      st.channels.edge = st.mode === "connecting" ? 1 : 0;
      st.channels.check = st.mode === "complete" ? 1 : 0;
      st.channels.stop = st.mode === "stopped" ? 1 : 0;
      st.channels.err = st.mode === "error" ? 1 : 0;
      drawNow();
    };

    const wake = () => {
      const st = stateRef.current;
      if (stopped || document.hidden || !st?.visible || st.paused || rafId || reduced) return;
      lastMs = 0;
      rafId = requestAnimationFrame(step);
    };

    const pauseNow = () => {
      if (rafId) {
        cancelAnimationFrame(rafId);
        rafId = 0;
      }
      lastMs = 0;
      snapToTarget();
    };

    let ro: ResizeObserver | null = null;
    if (fullStage && typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(() => {
        syncCanvasSize();
        if (reduced || stateRef.current?.paused) snapToTarget();
        else wake();
      });
      ro.observe(wrap);
    }

    const step = (now: number) => {
      rafId = 0;
      const st = stateRef.current;
      if (!st || stopped || document.hidden || !st.visible || st.paused) {
        lastMs = 0;
        return;
      }
      // Throttle full-stage idle ambient orb to ~30fps to cut GPU/CPU overhead.
      if (st.fullStage && st.mode === "idle" && st.hoverProx < 0.05 && st.pulse < 0.02 && st.ripple < 0.02 && now - lastFrameMs < 32) {
        rafId = requestAnimationFrame(step);
        return;
      }
      lastFrameMs = now;
      const dt = lastMs ? Math.min(0.05, Math.max(0.001, (now - lastMs) / 1000)) : 0.016;
      lastMs = now;
      if (st.isAnimated) st.t += dt;
      const k = 1 - Math.exp(-dt * 6.5);

      const goalX = st.targetX + st.aimY * 0.45 + (st.attentive > 0.1 && !st.hasPtr ? -0.14 : 0);
      const goalY = st.targetY + st.aimX * 0.65;
      st.tiltX += (goalX - st.tiltX) * Math.min(1, dt * 9);
      st.tiltY += (goalY - st.tiltY) * Math.min(1, dt * 9);
      st.hoverProx += (st.targetProx - st.hoverProx) * Math.min(1, dt * 8);
      st.attracting += (st.targetAttracting - st.attracting) * Math.min(1, dt * 7);
      st.attentive += (st.targetAttentive - st.attentive) * Math.min(1, dt * 6);

      st.spinOffsetX += st.spinVelX * dt;
      st.spinOffsetY += st.spinVelY * dt;
      st.spinVelX *= Math.exp(-dt * 3.4);
      st.spinVelY *= Math.exp(-dt * 3.0);

      st.pulse = st.pulse > 0.005 ? st.pulse * Math.exp(-dt * 2.8) : 0;
      st.greet = st.greet > 0.004 ? st.greet * Math.exp(-dt * 2.5) : 0;
      st.ripple = st.ripple > 0.005 ? st.ripple * Math.exp(-dt * 3.1) : 0;

      const dyn: OrbDynamicState = {
        greet: st.greet,
        ripple: st.ripple,
        attracting: st.attracting,
        attentive: st.attentive,
      };
      const count = st.seeds.length;
      let maxDelta = 0;
      for (let i = 0; i < count; i++) {
        const p = st.particles[i];
        const tg = orbParticleTarget(st.mode, st.seeds[i], i, count, st.t, dyn);
        const dx = tg.x - p.x;
        const dy = tg.y - p.y;
        const dz = tg.z - p.z;
        const da = tg.a - p.a;
        const dr = tg.r - p.r;
        p.x += dx * k;
        p.y += dy * k;
        p.z += dz * k;
        p.a += da * k;
        p.r += dr * k;
        const d = Math.abs(dx) + Math.abs(dy) + Math.abs(dz) + Math.abs(da);
        if (d > maxDelta) maxDelta = d;
      }

      const chTargets = {
        edge: st.mode === "connecting" ? 1 : 0,
        check: st.mode === "complete" ? 1 : 0,
        stop: st.mode === "stopped" ? 1 : 0,
        err: st.mode === "error" ? 1 : 0,
      };
      for (const key of ["edge", "check", "stop", "err"] as const) {
        const diff = chTargets[key] - st.channels[key];
        st.channels[key] += diff * k;
        if (Math.abs(diff) > maxDelta) maxDelta = Math.abs(diff);
      }

      drawNow(now);
      if (
        !st.isAnimated &&
        maxDelta < 0.004 &&
        Math.abs(st.tiltX) < 0.002 &&
        Math.abs(st.tiltY) < 0.002 &&
        Math.abs(st.spinVelX) < 0.002 &&
        Math.abs(st.spinVelY) < 0.002 &&
        st.hoverProx < 0.005 &&
        st.pulse < 0.005 &&
        st.greet < 0.004 &&
        st.ripple < 0.005
      ) {
        snapToTarget();
        lastMs = 0;
        return;
      }
      rafId = requestAnimationFrame(step);
    };

    if (stateRef.current) {
      stateRef.current.wake = wake;
      stateRef.current.pauseNow = pauseNow;
    }
    const onVis = () => {
      if (!document.hidden) wake();
    };

    let io: IntersectionObserver | null = null;
    if (typeof IntersectionObserver !== "undefined") {
      io = new IntersectionObserver(
        (entries) => {
          const st = stateRef.current;
          if (!st || entries.length === 0) return;
          st.visible = entries[0].isIntersecting;
          if (st.visible) wake();
        },
        { threshold: 0.01 },
      );
      io.observe(wrap);
    }

    const onPointerMove = (e: PointerEvent) => {
      if (!interactive || e.pointerType === "touch") return;
      const st = stateRef.current;
      if (!st || !st.visible) return;
      const rect = wrap.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const cx = rect.left + rect.width * 0.5;
      const cy = rect.top + rect.height * (st.fullStage ? st.centerYRatio : 0.5);
      const dx = e.clientX - cx;
      const dy = e.clientY - cy;
      const reach = st.fullStage
        ? Math.max(420, Math.min(rect.width, rect.height) * 0.95)
        : Math.max(240, rect.width * 1.45);
      const nx = Math.max(-1, Math.min(1, dx / reach));
      const ny = Math.max(-1, Math.min(1, dy / reach));
      st.targetY = nx * 0.92;
      st.targetX = -ny * 0.92;
      const dist = Math.hypot(dx, dy);
      st.targetProx = Math.max(0, 1 - dist / reach);

      const lx = e.clientX - rect.left;
      const ly = e.clientY - rect.top;
      const pad = st.fullStage ? 0 : 24;
      if (lx >= -pad && lx <= rect.width + pad && ly >= -pad && ly <= rect.height + pad) {
        st.localPtrX = lx;
        st.localPtrY = ly;
        st.hasLocalPtr = true;
      } else {
        st.hasLocalPtr = false;
      }

      if (st.hasPtr && dist < (st.fullStage ? reach : Math.max(180, rect.width * 0.85))) {
        const pdx = e.clientX - st.lastPtrX;
        const pdy = e.clientY - st.lastPtrY;
        st.spinVelY = Math.max(-5.5, Math.min(5.5, st.spinVelY + Math.max(-3.5, Math.min(3.5, pdx * 0.036))));
        st.spinVelX = Math.max(-4.5, Math.min(4.5, st.spinVelX + Math.max(-2.5, Math.min(2.5, -pdy * 0.028))));
      }
      st.lastPtrX = e.clientX;
      st.lastPtrY = e.clientY;
      st.hasPtr = true;
      st.wake?.();
    };
    const resetPointer = () => {
      const st = stateRef.current;
      if (!st) return;
      st.targetX = 0;
      st.targetY = 0;
      st.targetProx = 0;
      st.hasPtr = false;
      st.hasLocalPtr = false;
      st.wake?.();
    };

    const onMotionChange = (e: MediaQueryListEvent) => {
      reduced = e.matches;
      if (reduced) {
        if (rafId) {
          cancelAnimationFrame(rafId);
          rafId = 0;
        }
        snapToTarget();
      } else {
        wake();
      }
    };
    motionMq?.addEventListener?.("change", onMotionChange);
    document.addEventListener("visibilitychange", onVis);
    if (interactive) {
      window.addEventListener("pointermove", onPointerMove, { passive: true });
    }
    document.documentElement.addEventListener("mouseleave", resetPointer);
    window.addEventListener("blur", resetPointer);
    if (reduced || stateRef.current?.paused) snapToTarget();
    else wake();

    return () => {
      stopped = true;
      motionMq?.removeEventListener?.("change", onMotionChange);
      if (io) io.disconnect();
      if (ro) ro.disconnect();
      document.removeEventListener("visibilitychange", onVis);
      if (interactive) {
        window.removeEventListener("pointermove", onPointerMove);
      }
      document.documentElement.removeEventListener("mouseleave", resetPointer);
      window.removeEventListener("blur", resetPointer);
      if (rafId) cancelAnimationFrame(rafId);
      if (stateRef.current) {
        stateRef.current.wake = null;
        stateRef.current.pauseNow = null;
      }
    };
  }, [size, variant, fullStage, centerYRatio, interactive, sphereMetricsRef]);

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!interactive || !stateRef.current) return;
    const st = stateRef.current;
    st.pulse = 1;
    st.ripple = 1;
    st.spinVelY = Math.max(-5.5, Math.min(5.5, st.spinVelY + 2.4));
    st.spinVelX = Math.max(-4.5, Math.min(4.5, st.spinVelX + (Math.random() - 0.5) * 1.1));
    st.lastPtrX = e.clientX;
    st.lastPtrY = e.clientY;
    const rect = wrapRef.current?.getBoundingClientRect();
    if (rect) {
      st.localPtrX = e.clientX - rect.left;
      st.localPtrY = e.clientY - rect.top;
      st.hasLocalPtr = true;
    }
    st.hasPtr = true;
    st.targetProx = 0.9;
    st.wake?.();
  };

  return (
    <div
      ref={wrapRef}
      onPointerDown={handlePointerDown}
      style={fullStage ? undefined : { width: size, height: size }}
      className={`relative flex shrink-0 items-center justify-center select-none ${
        fullStage ? "h-full w-full overflow-hidden" : ""
      } ${interactive ? "cursor-pointer touch-pan-y" : ""} ${className}`}
    >
      <canvas
        ref={canvasRef}
        style={fullStage ? undefined : { width: size, height: size }}
        className="relative block"
        aria-hidden="true"
      />
    </div>
  );
}

export function resolveOrbMode(
  activeMsg: UiChatMessage | null | undefined,
  isRunning: boolean,
  settleKind: "complete" | "error" | null,
  pendingApprovalsCount = 0,
  listening = false,
): OrbMode {
  if (pendingApprovalsCount > 0) return "breathing";
  if (!isRunning) {
    if (listening) return "listening";
    if (settleKind === "error") return "error";
    if (settleKind === "complete") return "complete";
    return "idle";
  }
  const statusNote = activeMsg?.statusNote || "";
  if (activeMsg?.stage === "eis") return "searching";
  if (activeMsg?.stage === "tool") return "working";
  if (/подтвержд|approval/i.test(statusNote)) return "breathing";
  const tools = activeMsg?.tools || [];
  const runningTool = [...tools].reverse().find((t) => t.resultText === undefined);
  if (runningTool) {
    const hint = `${runningTool.name} ${runningTool.argsText || ""}`;
    if (ORB_CONNECT_RE.test(hint)) return "connecting";
    if (ORB_SEARCH_RE.test(hint)) return "searching";
    return "working";
  }
  if (/подключ|connecting/i.test(statusNote)) return "connecting";
  if (activeMsg?.text && activeMsg.text.trim()) return "composing";
  return "solving";
}

export function computeHoloProgress({
  activeMsg,
  isRunning,
  settleKind,
  pendingApprovalsCount = 0,
  listening = false,
  lang,
  brand,
}: {
  activeMsg?: UiChatMessage | null;
  isRunning: boolean;
  settleKind: "complete" | "error" | null;
  pendingApprovalsCount?: number;
  listening?: boolean;
  lang: UiLang;
  brand: BrandConfig;
}) {
  const ru = lang !== "en";
  const tools = activeMsg?.tools || [];
  const completedTools = tools.filter((t) => t.resultText !== undefined).length;
  const runningTool = [...tools].reverse().find((t) => t.resultText === undefined);

  const orbMode = resolveOrbMode(activeMsg, isRunning, settleKind, pendingApprovalsCount, listening);
  const isIdle = orbMode === "idle" || orbMode === "listening";
  const isDone = orbMode === "complete";
  const isErr = orbMode === "error";

  const turnStep = activeMsg?.turnStep;
  const pct = isDone ? 100 : isIdle || !turnStep || turnStep.limit <= 0
    ? 0
    : Math.max(0, Math.min(99, Math.floor((turnStep.current - 1) / turnStep.limit * 100)));

  const hasReasoning = Boolean(activeMsg?.reasoning?.trim());
  const customNote =
    activeMsg?.statusNote && !/^step \d+:/i.test(activeMsg.statusNote)
      ? activeMsg.statusNote
      : undefined;

  const catalogStage = isRunning && catalogStageLabel(activeMsg?.stage, ru);
  const modeLabel =
    orbMode === "listening"
      ? ru
        ? "Слушает голос…"
        : "Listening…"
      : isIdle
        ? ru
          ? `${brand.agentNameRu} ${brand.agentGenderRu === "m" ? "готов" : "готова"}`
          : `${brand.agentNameEn} ready`
        : orbMode === "complete"
          ? ru
            ? "Готово"
            : "Complete"
          : orbMode === "error"
            ? ru
              ? "Ошибка выполнения"
              : "Execution error"
            : orbMode === "breathing"
              ? ru
                ? "Ждёт подтверждения"
                : "Waiting for approval"
              : orbMode === "connecting"
                ? ru
                  ? "Подключение к модели / MCP"
                  : "Connecting"
                : orbMode === "searching"
                  ? ru
                    ? "Поиск и чтение данных"
                    : "Searching & reading"
                  : orbMode === "working"
                    ? runningTool
                      ? humanToolName(runningTool.name, lang)
                      : ru
                        ? "Выполнение инструмента"
                        : "Running tool"
                    : orbMode === "composing"
                      ? ru
                        ? "Формирует ответ"
                        : "Composing response"
                      : hasReasoning
                        ? ru
                          ? "Думает над задачей"
                          : "Solving & reasoning"
                        : customNote || tools.length > 0
                          ? ru
                            ? "Выполняет задачу"
                            : "Working on task"
                          : ru
                            ? "Генерирует ответ"
                            : "Generating response";

  const subtitle =
    orbMode === "listening"
      ? ru
        ? "Голосовой ввод активен"
        : "Voice input active"
      : isIdle
        ? ru
          ? "Ожидание запроса"
          : "Waiting for prompt"
        : isDone
          ? ru
            ? "Задача завершена"
            : "Task completed"
          : isErr
            ? activeMsg?.error || (ru ? "Выполнение прервано" : "Execution failed")
            : runningTool
              ? ru
                ? `Выполняется: ${humanToolName(runningTool.name, lang)}`
                : `Running: ${humanToolName(runningTool.name, lang)}`
              : activeMsg?.text?.trim()
                ? ru
                  ? "Потоковая запись ответа…"
                  : "Streaming response…"
                : customNote
                  ? customNote
                  : hasReasoning
                    ? ru
                      ? `Размышляет · ${activeMsg!.reasoning!.length.toLocaleString()} симв.`
                      : `Reasoning · ${activeMsg!.reasoning!.length.toLocaleString()} chars`
                    : tools.length > 0
                      ? ru
                        ? `Шаг выполнен: ${humanToolName(tools[tools.length - 1].name, lang)}`
                        : `Completed: ${humanToolName(tools[tools.length - 1].name, lang)}`
                      : ru
                        ? "Обработка запроса…"
                        : "Processing request…";

  return {
    orbMode,
    isIdle,
    isDone,
    isErr,
    pct,
    modeLabel: catalogStage || modeLabel,
    subtitle: catalogStage && activeMsg?.traceId
      ? `${ru ? "ID запроса" : "Request ID"} ${activeMsg.traceId}`
      : subtitle,
    tools,
    completedTools,
    totalTools: tools.length,
    runningTool,
  };
}

export function HoloProgressBar({
  activeMsg,
  lang,
  isRunning,
  embedded = true,
  hideWhenIdle = false,
  pendingApprovalsCount = 0,
  orbSlotRef,
  orbHidden = false,
  reaction,
}: HoloProgressBarProps) {
  const ru = lang !== "en";
  const brand = useBrand();
  const [expanded, setExpanded] = useState(false);
  const [elapsedS, setElapsedS] = useState(0);
  const [settleKind, setSettleKind] = useState<"complete" | "error" | null>(null);
  const wasRunningRef = useRef(false);

  useEffect(() => {
    if (isRunning) {
      wasRunningRef.current = true;
      setSettleKind(null);
      setElapsedS(0);
      const started = Date.now();
      const id = window.setInterval(() => {
        setElapsedS(Math.floor((Date.now() - started) / 1000));
      }, 500);
      return () => window.clearInterval(id);
    }
    if (wasRunningRef.current) {
      wasRunningRef.current = false;
      setSettleKind(activeMsg?.error ? "error" : "complete");
      const timer = window.setTimeout(() => setSettleKind(null), 2600);
      return () => window.clearTimeout(timer);
    }
  }, [isRunning, activeMsg?.id, activeMsg?.error]);

  useEffect(() => {
    if (!isRunning && settleKind === null) {
      setExpanded(false);
    }
  }, [isRunning, settleKind]);

  const progress = useMemo(
    () =>
      computeHoloProgress({
        activeMsg,
        isRunning,
        settleKind,
        pendingApprovalsCount,
        listening: reaction?.listening,
        lang,
        brand,
      }),
    [activeMsg, isRunning, settleKind, pendingApprovalsCount, reaction?.listening, lang, brand],
  );

  const { orbMode, isIdle, isDone, isErr, pct, modeLabel, subtitle, tools, completedTools } = progress;

  if (hideWhenIdle && isIdle && !reaction?.listening) {
    return null;
  }

  const mins = Math.floor(elapsedS / 60);
  const secs = String(elapsedS % 60).padStart(2, "0");
  const dots = 18;
  const filledDots = Math.floor((pct / 100) * dots);
  const orbDim = embedded ? 42 : 48;

  const containerCls = embedded
    ? "mb-1.5 border-b border-[var(--border)]/70 pb-1.5 transition-colors sm:mb-2 sm:pb-2"
    : `mb-2 rounded-2xl border px-3 py-2.5 shadow-lg backdrop-blur-md transition-colors ${
        isErr
          ? "border-[var(--danger)]/60 bg-[var(--surface)]/95"
          : isDone
            ? "border-[var(--ok)]/50 bg-[var(--surface)]/95"
            : "border-[var(--border-strong)] bg-[var(--surface)]/95"
      }`;

  return (
    <div className={containerCls}>
      <div className="flex items-center gap-2 sm:gap-2.5">
        <div
          ref={orbSlotRef}
          style={{ width: orbDim, height: orbDim }}
          className={`flex shrink-0 items-center justify-center transition-opacity duration-150 ${
            orbHidden ? "opacity-0" : "opacity-100"
          }`}
        >
          <MorphOrb mode={orbMode} size={orbDim} variant="standard" reaction={reaction} />
        </div>

        <div className="min-w-0 flex-1 overflow-hidden">
          <div className="flex min-w-0 items-center gap-1.5">
            <span
              className={`min-w-0 truncate text-xs font-semibold ${
                isIdle
                  ? "text-[var(--text-2)]"
                  : isErr
                    ? "text-[var(--danger)]"
                    : isDone
                      ? "text-[var(--ok)]"
                      : "text-[var(--accent)]"
              }`}
            >
              {modeLabel}
            </span>
            {!isIdle && (
              <span
                className={`shrink-0 rounded-md px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                  isErr
                    ? "bg-[var(--danger)]/15 text-[var(--danger)]"
                    : isDone
                      ? "bg-[var(--ok)]/15 text-[var(--ok)]"
                      : "bg-[var(--accent-soft)] text-[var(--accent)]"
                }`}
              >
                {tools.length > 0 ? `${completedTools}/${tools.length}` : `${mins}:${secs}`}
              </span>
            )}
          </div>
          <div
            className={`hidden truncate font-mono text-[11px] sm:block ${
              isRunning ? "miyori-shimmer-text" : "text-[var(--muted)]"
            }`}
          >
            {subtitle}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-2 font-mono text-[11px] tabular-nums text-[var(--muted)]">
          {isIdle ? (
            <span className="font-semibold text-[var(--muted)]">0%</span>
          ) : (
            <>
              <span className="hidden sm:inline">
                {mins}:{secs}
              </span>
              <span className="font-semibold text-[var(--text)]">{pct}%</span>
              {tools.length > 0 && (
                <button
                  type="button"
                  onClick={() => setExpanded((v) => !v)}
                  aria-label={ru ? "Показать шаги" : "Toggle steps"}
                  className="cursor-pointer rounded p-0.5 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
                >
                  {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {/* Compact linear bar on <sm */}
      <div
        className="mt-1 h-1 w-full overflow-hidden rounded-full bg-[var(--surface-2)] sm:hidden"
        role="progressbar"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className={`h-full w-full origin-left rounded-full transition-transform duration-300 ${
            isErr ? "bg-[var(--danger)]" : isDone ? "bg-[var(--ok)]" : "bg-[var(--accent)]"
          }`}
          style={{ transform: `scaleX(${Math.max(0, Math.min(100, pct)) / 100})` }}
        />
      </div>

      {/* Dotted illuminated progress bar on sm+ */}
      <div
        className="mt-1.5 hidden items-center justify-between gap-1 rounded-full border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1 sm:flex"
        role="progressbar"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        {Array.from({ length: dots }).map((_, idx) => {
          const isLit = idx < filledDots;
          const isHead = isRunning && idx === filledDots - 1;
          const dotColor = isErr ? "bg-[var(--danger)]" : isDone ? "bg-[var(--ok)]" : "bg-[var(--accent)]";
          return (
            <span
              key={idx}
              className={`h-1.5 w-1.5 rounded-full transition-[transform,opacity,background-color] duration-200 ${
                isIdle
                  ? "bg-[var(--border-strong)]/45 opacity-60"
                  : isHead
                    ? `scale-125 ${dotColor} opacity-100`
                    : isLit
                      ? `${dotColor} opacity-80`
                      : "bg-[var(--border-strong)]/60 opacity-65"
              }`}
            />
          );
        })}
      </div>

      {expanded && !isIdle && tools.length > 0 && (
        <div className="mt-2 max-h-28 space-y-1 overflow-y-auto border-t border-[var(--border)] pt-2">
          {tools.map((tool, i) => {
            const done = tool.resultText !== undefined;
            return (
              <div
                key={tool.id}
                className="flex items-center gap-2 rounded-lg bg-[var(--surface-2)]/60 px-2 py-1 text-[11px]"
              >
                {done ? (
                  <Check className="h-3 w-3 shrink-0 text-[var(--ok)]" />
                ) : (
                  <Loader2 className="h-3 w-3 shrink-0 animate-spin text-[var(--accent)]" />
                )}
                <span className="truncate font-mono text-[var(--text-2)]">
                  {i + 1}. {humanToolName(tool.name, lang)}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
