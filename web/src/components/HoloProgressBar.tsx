"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, ChevronUp, Loader2 } from "lucide-react";
import { humanToolName } from "@/lib/i18n";
import type { UiChatMessage, UiLang } from "@/lib/types";
import { useBrand } from "./BrandProvider";

interface HoloProgressBarProps {
  activeMsg?: UiChatMessage | null;
  lang: UiLang;
  isRunning: boolean;
  embedded?: boolean;
}

type OrbMode =
  | "idle"
  | "connecting"
  | "solving"
  | "searching"
  | "working"
  | "composing"
  | "breathing"
  | "complete"
  | "stopped"
  | "error";

interface OrbSeed {
  fx: number;
  fy: number;
  fz: number;
  fth: number;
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
}

const ORB_N = 128;
const ORB_SEEDS: OrbSeed[] = (() => {
  const out: OrbSeed[] = [];
  const ga = Math.PI * (3 - Math.sqrt(5));
  const rings = 8;
  const perRing = 16;
  for (let i = 0; i < ORB_N; i++) {
    const fy = 1 - ((i + 0.5) / ORB_N) * 2;
    const fr = Math.sqrt(Math.max(0, 1 - fy * fy));
    const fth = ga * i;
    const row = Math.floor(i / perRing);
    const col = i % perRing;
    const latPhi = ((row + 0.8) / (rings + 0.6)) * Math.PI;
    const latTh = (col / perRing) * Math.PI * 2;
    const h1 = ((i * 37 + 13) % 97) / 97;
    const h2 = ((i * 53 + 29) % 89) / 89;
    const h3 = ((i * 71 + 7) % 83) / 83;
    out.push({
      fx: Math.cos(fth) * fr,
      fy,
      fz: Math.sin(fth) * fr,
      fth,
      row,
      col,
      latPhi,
      latTh,
      h1,
      h2,
      h3,
      nodePhi: Math.acos(1 - (2 * ((i % 26) + 0.5)) / 26),
      nodeTh: Math.PI * (1 + Math.sqrt(5)) * (i % 26),
    });
  }
  return out;
})();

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

function orbParticleTarget(mode: OrbMode, i: number, t: number): ParticleState {
  const s = ORB_SEEDS[i];
  if (mode === "complete" || mode === "stopped" || mode === "error") {
    const ang = (i / ORB_N) * Math.PI * 2 - Math.PI / 2;
    const jitter = mode === "error" ? (((i * 3) % 5) - 2) * 0.045 : 0;
    const visible = i % 3 === 0;
    const rad = 1.02 + jitter;
    const [x, y, z] = rot3(Math.cos(ang) * rad, Math.sin(ang) * rad, 0, 0.12, -0.08);
    return { x, y, z, a: visible ? (mode === "stopped" ? 0.52 : 0.78) : 0, r: visible ? 0.78 : 0.4 };
  }
  if (mode === "idle") {
    const rad = 0.94 + Math.sin(t * 0.9 + s.h2 * 6.283) * 0.035;
    const [x, y, z] = rot3(
      s.fx * rad,
      s.fy * rad,
      s.fz * rad,
      0.22 + Math.sin(t * 0.32) * 0.1,
      t * 0.26,
    );
    const a = 0.28 + 0.56 * (0.5 + 0.5 * Math.sin(t * 1.35 + s.h1 * 6.283));
    const r = 0.52 + 0.3 * s.h3;
    return { x, y, z, a, r };
  }
  if (mode === "breathing") {
    const b = Math.sin(t * 1.9);
    const outer = i < 84;
    const idx = outer ? i : i - 84;
    const cnt = outer ? 84 : 44;
    const ang = (idx / cnt) * Math.PI * 2 + (outer ? t * 0.22 : -t * 0.3);
    const rad = outer ? 0.98 + b * 0.07 : 0.66 - b * 0.05;
    const visible = idx % 2 === 0;
    const [x, y, z] = rot3(
      Math.cos(ang) * rad,
      Math.sin(ang) * rad,
      Math.sin(ang * 2) * 0.06,
      0.12,
      Math.sin(t * 0.5) * 0.12,
    );
    return { x, y, z, a: visible ? (outer ? 0.82 : 0.42) : 0, r: outer ? 0.74 : 0.6 };
  }
  if (mode === "solving") {
    const lock = Math.sin(t * 0.85);
    const rowDir = s.row % 2 === 0 ? 1 : -1;
    const twist = Math.max(0, lock) * 0.55 * rowDir;
    const th = s.latTh + t * 0.42 * rowDir + twist;
    const sp = Math.sin(s.latPhi);
    const cp = Math.cos(s.latPhi);
    const [x, y, z] = rot3(sp * Math.cos(th), cp, sp * Math.sin(th), 0.32, t * 0.38);
    return { x, y, z, a: 0.84, r: 0.72 };
  }
  if (mode === "searching") {
    const [x, y, z] = rot3(s.fx, s.fy, s.fz, 0.26, t * 0.52);
    const scan = (t * 2.1) % (Math.PI * 2);
    const ang = (Math.atan2(x, z) + Math.PI * 2) % (Math.PI * 2);
    let diff = Math.abs(ang - scan);
    if (diff > Math.PI) diff = Math.PI * 2 - diff;
    const beam = Math.max(0, 1 - diff / 0.52);
    return { x, y, z, a: 0.36 + beam * 0.64, r: 0.62 + beam * 0.44 };
  }
  if (mode === "composing") {
    const col = i % 16;
    const row = Math.floor(i / 16);
    const u = (col / 16) * Math.PI * 2 + t * 0.42;
    const v = ((row + 0.6) / 8.2) * Math.PI;
    const sp = Math.sin(v);
    const cp = Math.cos(v);
    const ripple = Math.sin(u * 2 - t * 2.8 + row * 0.65) * 0.11 * sp;
    const rad = 0.98 + ripple;
    const [x, y, z] = rot3(sp * Math.cos(u) * rad, cp * rad, sp * Math.sin(u) * rad, 0.26, t * 0.32);
    const crest = 0.5 + 0.5 * Math.sin(u * 2 - t * 2.8 + row * 0.65);
    return { x, y, z, a: 0.32 + crest * 0.66, r: 0.62 + crest * 0.3 };
  }
  if (mode === "working") {
    const phi0 = Math.acos(Math.max(-1, Math.min(1, s.fy)));
    const flow = t * (0.9 + 0.55 * Math.sin(phi0 * 2 - t * 1.2));
    const th = s.fth + flow;
    const phi = Math.max(0.14, Math.min(Math.PI - 0.14, phi0 + Math.sin(t * 1.7 + s.h1 * 6.283) * 0.16));
    const sp = Math.sin(phi);
    const cp = Math.cos(phi);
    const rad = 0.96 + 0.06 * Math.sin(t * 2.4 + s.h2 * 6.283);
    const [x, y, z] = rot3(sp * Math.cos(th) * rad, cp * rad, sp * Math.sin(th) * rad, 0.24, t * 0.45);
    const pulse = 0.5 + 0.5 * Math.sin(t * 3.2 + s.h3 * 6.283);
    return { x, y, z, a: 0.34 + pulse * 0.62, r: 0.6 + pulse * 0.34 };
  }
  // connecting: 26 bright constellation nodes on sphere shell + faint atmospheric sphere dust
  if (i < 26) {
    const phi = s.nodePhi + Math.sin(t * (0.24 + s.h1 * 0.3) + s.h2 * 6.283) * 0.22;
    const th = s.nodeTh + t * (0.28 + s.h3 * 0.26);
    const [x, y, z] = rot3(Math.sin(phi) * Math.cos(th), Math.cos(phi), Math.sin(phi) * Math.sin(th), 0.22, t * 0.22);
    return { x, y, z, a: 0.94, r: 0.86 };
  }
  const [x, y, z] = rot3(s.fx * 0.96, s.fy * 0.96, s.fz * 0.96, 0.22, t * 0.26);
  return { x, y, z, a: 0.2, r: 0.52 };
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

function drawMorphOrb(
  ctx: CanvasRenderingContext2D,
  size: number,
  particles: ParticleState[],
  channels: { edge: number; check: number; stop: number; err: number },
  t: number,
  isDark: boolean,
  accentRgb: [number, number, number],
  tiltX: number,
  tiltY: number,
  hoverProx = 0,
  idleEdgeBoost = 0,
) {
  const cx = size / 2;
  const cy = size / 2;
  const R = size * (0.39 + 0.04 * hoverProx);
  const fov = 3.4;
  const unit = size / 44;
  const mono = isDark ? [244, 244, 246] : [24, 24, 27];
  const rgba = (rgb: number[], a: number) =>
    `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;

  ctx.clearRect(0, 0, size, size);
  const projected = particles.map((p, i) => {
    const [rx, ry, rz] = tiltX || tiltY ? rot3(p.x, p.y, p.z, tiltX, tiltY) : [p.x, p.y, p.z];
    const s = fov / (fov - rz);
    return { sx: cx + rx * R * s, sy: cy + ry * R * s, z: rz, s, d: (rz + 1) * 0.5, a: p.a, r: p.r, i };
  });

  const edgeStrength = Math.max(channels.edge, idleEdgeBoost);
  if (edgeStrength > 0.01) {
    ctx.lineWidth = Math.max(0.55, unit * 0.6);
    const nodeCount = Math.min(26, particles.length);
    const activeEdges: [typeof projected[number], typeof projected[number]][] = [];
    for (let i = 0; i < nodeCount; i++) {
      const a0 = particles[i];
      const pa = projected[i];
      for (let j = i + 1; j < nodeCount; j++) {
        const b0 = particles[j];
        const dist = Math.hypot(a0.x - b0.x, a0.y - b0.y, a0.z - b0.z);
        if (dist < 0.95) {
          const pb = projected[j];
          const fade = (1 - dist / 0.95) * (0.2 + 0.8 * ((pa.d + pb.d) * 0.5)) * edgeStrength;
          ctx.strokeStyle = rgba(accentRgb, fade * (isDark ? 0.55 : 0.42));
          ctx.beginPath();
          ctx.moveTo(pa.sx, pa.sy);
          ctx.lineTo(pb.sx, pb.sy);
          ctx.stroke();
          if (activeEdges.length < 4 && fade > 0.22) activeEdges.push([pa, pb]);
        }
      }
    }
    for (let k = 0; k < activeEdges.length; k++) {
      const [pa, pb] = activeEdges[k];
      const u = (t * 0.85 + k * 0.33) % 1;
      ctx.fillStyle = rgba(accentRgb, 0.95 * edgeStrength);
      ctx.beginPath();
      ctx.arc(pa.sx + (pb.sx - pa.sx) * u, pa.sy + (pb.sy - pa.sy) * u, Math.max(0.75, unit * 0.95), 0, Math.PI * 2);
      ctx.fill();
    }
  }

  projected.sort((a, b) => a.z - b.z);
  for (const p of projected) {
    if (p.a < 0.015) continue;
    const depthAlpha = p.a * (0.16 + 0.84 * Math.pow(p.d, 1.15));
    const rgb = p.i % 5 === 0 ? accentRgb : mono;
    ctx.fillStyle = rgba(rgb, depthAlpha * (isDark ? 0.96 : 0.88));
    ctx.beginPath();
    ctx.arc(p.sx, p.sy, Math.max(0.45, p.r * unit * p.s), 0, Math.PI * 2);
    ctx.fill();
  }

  if (channels.check > 0.02 || channels.stop > 0.02 || channels.err > 0.02) {
    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.lineWidth = Math.max(1.65, size * 0.042);
    if (channels.check > 0.02) {
      ctx.strokeStyle = rgba(isDark ? [74, 222, 128] : [31, 122, 83], 0.92 * channels.check);
      ctx.beginPath();
      ctx.moveTo(cx - size * 0.12, cy + size * 0.01);
      ctx.lineTo(cx - size * 0.03, cy + size * 0.1);
      ctx.lineTo(cx + size * 0.13, cy - size * 0.09);
      ctx.stroke();
    }
    if (channels.stop > 0.02) {
      ctx.fillStyle = rgba(mono, 0.68 * channels.stop);
      const sq = size * 0.15;
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(cx - sq / 2, cy - sq / 2, sq, sq, size * 0.032);
      else ctx.rect(cx - sq / 2, cy - sq / 2, sq, sq);
      ctx.fill();
    }
    if (channels.err > 0.02) {
      const errRgb = isDark ? [248, 113, 113] : [185, 28, 28];
      ctx.strokeStyle = rgba(errRgb, 0.9 * channels.err);
      ctx.fillStyle = rgba(errRgb, 0.9 * channels.err);
      ctx.beginPath();
      ctx.moveTo(cx, cy - size * 0.12);
      ctx.lineTo(cx, cy + size * 0.03);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(cx, cy + size * 0.11, Math.max(1.1, size * 0.026), 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }
}

function MorphOrb({ mode, size = 44 }: { mode: OrbMode; size?: number }) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stateRef = useRef<{
    mode: OrbMode;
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
    spinOffset: number;
    spinVel: number;
    lastPtrX: number;
    lastPtrY: number;
    hasPtr: boolean;
    wake: (() => void) | null;
  } | null>(null);

  if (!stateRef.current) {
    const t0 = 1.2;
    stateRef.current = {
      mode,
      isAnimated: true,
      particles: Array.from({ length: ORB_N }, (_, i) => orbParticleTarget(mode, i, t0)),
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
      spinOffset: 0,
      spinVel: 0,
      lastPtrX: 0,
      lastPtrY: 0,
      hasPtr: false,
      wake: null,
    };
  }

  const isAnimated =
    mode === "idle" ||
    mode === "solving" ||
    mode === "searching" ||
    mode === "working" ||
    mode === "composing" ||
    mode === "connecting" ||
    mode === "breathing";
  stateRef.current.mode = mode;
  stateRef.current.isAnimated = isAnimated;

  useEffect(() => {
    stateRef.current?.wake?.();
  }, [mode, isAnimated]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const wrap = wrapRef.current;
    if (!canvas || !wrap) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(3, Math.max(2, window.devicePixelRatio || 2));
    const px = Math.round(size * dpr);
    if (canvas.width !== px || canvas.height !== px) {
      canvas.width = px;
      canvas.height = px;
    }

    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    let rafId = 0;
    let lastMs = 0;
    let lastStyleMs = -1000;
    let cachedIsDark = true;
    let cachedAccentRgb: [number, number, number] = [201, 104, 102];
    let stopped = false;

    const refreshTheme = (now: number) => {
      if (now - lastStyleMs < 350) return;
      lastStyleMs = now;
      cachedIsDark = document.documentElement.classList.contains("dark");
      const accentRaw = getComputedStyle(document.documentElement).getPropertyValue("--accent");
      cachedAccentRgb = parseCssColorRgb(accentRaw, [201, 104, 102]);
    };

    const drawNow = (now = performance.now()) => {
      const st = stateRef.current;
      if (!st) return;
      refreshTheme(now);
      const idleEdgeBoost = st.mode === "idle" ? st.hoverProx * 0.42 : 0;
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawMorphOrb(
        ctx,
        size,
        st.particles,
        st.channels,
        st.t,
        cachedIsDark,
        cachedAccentRgb,
        st.tiltX,
        st.tiltY + st.spinOffset,
        st.hoverProx,
        idleEdgeBoost,
      );
      ctx.restore();
    };

    const snapToTarget = () => {
      const st = stateRef.current;
      if (!st) return;
      for (let i = 0; i < ORB_N; i++) st.particles[i] = orbParticleTarget(st.mode, i, st.t);
      st.channels.edge = st.mode === "connecting" ? 1 : 0;
      st.channels.check = st.mode === "complete" ? 1 : 0;
      st.channels.stop = st.mode === "stopped" ? 1 : 0;
      st.channels.err = st.mode === "error" ? 1 : 0;
      drawNow();
    };

    if (reduced) {
      snapToTarget();
      return;
    }

    const step = (now: number) => {
      rafId = 0;
      if (stopped || document.hidden) {
        lastMs = 0;
        return;
      }
      const st = stateRef.current;
      if (!st) return;
      const dt = lastMs ? Math.min(0.05, Math.max(0.001, (now - lastMs) / 1000)) : 0.016;
      lastMs = now;
      if (st.isAnimated) st.t += dt;
      const k = 1 - Math.exp(-dt * 6.2);
      st.tiltX += (st.targetX - st.tiltX) * Math.min(1, dt * 10);
      st.tiltY += (st.targetY - st.tiltY) * Math.min(1, dt * 10);
      st.hoverProx += (st.targetProx - st.hoverProx) * Math.min(1, dt * 8);
      st.spinOffset += st.spinVel * dt;
      st.spinVel *= Math.exp(-dt * 3.5);

      let maxDelta = 0;
      for (let i = 0; i < ORB_N; i++) {
        const p = st.particles[i];
        const tg = orbParticleTarget(st.mode, i, st.t);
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
        Math.abs(st.spinVel) < 0.002 &&
        st.hoverProx < 0.005
      ) {
        snapToTarget();
        lastMs = 0;
        return;
      }
      rafId = requestAnimationFrame(step);
    };

    const wake = () => {
      if (stopped || document.hidden || rafId) return;
      lastMs = 0;
      rafId = requestAnimationFrame(step);
    };

    if (stateRef.current) stateRef.current.wake = wake;
    const onVis = () => {
      if (!document.hidden) wake();
    };
    const onPointerMove = (e: PointerEvent) => {
      const st = stateRef.current;
      if (!st) return;
      const rect = canvas.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const dx = e.clientX - cx;
      const dy = e.clientY - cy;
      const nx = Math.max(-1, Math.min(1, dx / 220));
      const ny = Math.max(-1, Math.min(1, dy / 220));
      st.targetY = nx * 0.95;
      st.targetX = -ny * 0.95;
      const dist = Math.hypot(dx, dy);
      st.targetProx = Math.max(0, 1 - dist / 240);
      if (st.hasPtr && dist < 150) {
        const pdx = e.clientX - st.lastPtrX;
        const pdy = e.clientY - st.lastPtrY;
        const impulse = Math.max(-3.5, Math.min(3.5, (pdx - pdy * 0.35) * 0.035));
        st.spinVel = Math.max(-5, Math.min(5, st.spinVel + impulse));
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
      st.wake?.();
    };

    document.addEventListener("visibilitychange", onVis);
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    document.documentElement.addEventListener("mouseleave", resetPointer);
    window.addEventListener("blur", resetPointer);
    wake();

    return () => {
      stopped = true;
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("pointermove", onPointerMove);
      document.documentElement.removeEventListener("mouseleave", resetPointer);
      window.removeEventListener("blur", resetPointer);
      if (rafId) cancelAnimationFrame(rafId);
      if (stateRef.current) stateRef.current.wake = null;
    };
  }, [size]);

  return (
    <div
      ref={wrapRef}
      style={{ width: size, height: size }}
      className="relative flex shrink-0 items-center justify-center rounded-full select-none"
    >
      <div
        className="pointer-events-none absolute inset-1 rounded-full opacity-20 blur-md"
        style={{ background: "var(--accent)" }}
      />
      <canvas ref={canvasRef} style={{ width: size, height: size }} className="relative" aria-hidden="true" />
    </div>
  );
}

function resolveOrbMode(
  activeMsg: UiChatMessage | null | undefined,
  isRunning: boolean,
  settleKind: "complete" | "error" | null,
): OrbMode {
  if (!isRunning) {
    if (settleKind === "error") return "error";
    if (settleKind === "complete") return "complete";
    return "idle";
  }
  const statusNote = activeMsg?.statusNote || "";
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

export function HoloProgressBar({ activeMsg, lang, isRunning, embedded = true }: HoloProgressBarProps) {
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

  const tools = useMemo(() => activeMsg?.tools || [], [activeMsg?.tools]);
  const completedTools = useMemo(() => tools.filter((t) => t.resultText !== undefined).length, [tools]);
  const runningTool = useMemo(() => [...tools].reverse().find((t) => t.resultText === undefined), [tools]);

  const orbMode = resolveOrbMode(activeMsg, isRunning, settleKind);
  const isIdle = orbMode === "idle";
  const isDone = orbMode === "complete";
  const isErr = orbMode === "error";

  const totalSlots = Math.max(tools.length + 1, activeMsg?.text ? 3 : 2);
  const completedSlots = completedTools + (activeMsg?.text ? 0.5 : 0) + (activeMsg?.reasoning ? 0.25 : 0);
  const pct = isIdle ? 0 : isDone ? 100 : Math.min(96, Math.max(8, Math.round((completedSlots / totalSlots) * 100)));

  const modeLabel =
    isIdle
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
              ? "Ожидание подтверждения"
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
                    : ru
                      ? "Думает над задачей"
                      : "Solving & reasoning";

  const subtitle = isIdle
    ? ru
      ? "Ожидание запроса"
      : "Waiting for prompt"
    : isDone
      ? ru
        ? "Задача завершена"
        : "Task completed"
      : isErr
        ? activeMsg?.error || (ru ? "Выполнение прервано" : "Execution failed")
        : activeMsg?.statusNote ||
          (runningTool
            ? ru
              ? `Шаг ${tools.length}: ${humanToolName(runningTool.name, lang)}`
              : `Step ${tools.length}: ${humanToolName(runningTool.name, lang)}`
            : ru
              ? "Потоковая обработка ответа…"
              : "Processing stream…");

  const mins = Math.floor(elapsedS / 60);
  const secs = String(elapsedS % 60).padStart(2, "0");
  const dots = 18;
  const filledDots = isIdle ? 0 : Math.max(1, Math.round((pct / 100) * dots));

  const containerCls = embedded
    ? "mb-2 border-b border-[var(--border)]/70 pb-2 transition-colors"
    : `mb-2 rounded-2xl border px-3 py-2.5 shadow-lg backdrop-blur-md transition-colors ${
        isErr
          ? "border-[var(--danger)]/60 bg-[var(--surface)]/95"
          : isDone
            ? "border-[var(--ok)]/50 bg-[var(--surface)]/95"
            : "border-[var(--border-strong)] bg-[var(--surface)]/95"
      }`;

  return (
    <div className={containerCls}>
      <div className="flex items-center gap-2.5">
        <MorphOrb mode={orbMode} size={embedded ? 38 : 44} />

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span
              className={`truncate text-xs font-semibold ${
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
            <span
              className={`shrink-0 rounded-md px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                isIdle
                  ? "bg-[var(--surface-2)] text-[var(--muted)]"
                  : isErr
                    ? "bg-[var(--danger)]/15 text-[var(--danger)]"
                    : isDone
                      ? "bg-[var(--ok)]/15 text-[var(--ok)]"
                      : "bg-[var(--accent-soft)] text-[var(--accent)]"
              }`}
            >
              {!isIdle && tools.length > 0
                ? `${completedTools}/${tools.length}`
                : isIdle
                  ? ru
                    ? "Ожидание"
                    : "Idle"
                  : `${mins}:${secs}`}
            </span>
          </div>
          <div
            className={`truncate font-mono text-[11px] ${
              isRunning ? "miyori-shimmer-text" : "text-[var(--muted)]"
            }`}
          >
            {subtitle}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-2 font-mono text-[11px] tabular-nums text-[var(--muted)]">
          {isIdle ? (
            <>
              <span>—</span>
              <span className="font-semibold text-[var(--muted)]">0%</span>
            </>
          ) : (
            <>
              <span>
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

      {/* Dotted illuminated progress bar */}
      <div
        className="mt-1.5 flex items-center justify-between gap-1 rounded-full border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1"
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
              className={`h-1.5 w-1.5 rounded-full transition-all duration-300 ${
                isIdle
                  ? "bg-[var(--border-strong)]/45"
                  : isHead
                    ? `scale-125 ${dotColor} shadow-[0_0_8px_var(--accent)]`
                    : isLit
                      ? `${dotColor}/80`
                      : "bg-[var(--border-strong)]/60"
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
