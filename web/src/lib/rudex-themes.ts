import type { BgGradientId, FontChoice, UiStyleId } from "./types";

export interface RudexThemeDef {
  id: string;
  nameRu: string;
  nameEn: string;
  isDark: boolean;
  bg: string;
  surface: string;
  surface2: string;
  border: string;
  borderStrong: string;
  text: string;
  text2: string;
  muted: string;
  accent: string;
  accentHover: string;
  accentSoft: string;
  accentBorder: string;
}

export const RUDEX_THEMES: RudexThemeDef[] = [
  {
    id: "miyori-light",
    nameRu: "Miyori Тёплая",
    nameEn: "Miyori Warm Light",
    isDark: false,
    bg: "#faf9f7",
    surface: "#ffffff",
    surface2: "#f4f1ef",
    border: "#e6e0de",
    borderStrong: "#bfb3b0",
    text: "#1b1717",
    text2: "#524949",
    muted: "#6e6262",
    accent: "#b24c4a",
    accentHover: "#963937",
    accentSoft: "#f8eded",
    accentBorder: "#e8c6c5",
  },
  {
    id: "miyori-dark",
    nameRu: "Miyori Тёмная",
    nameEn: "Miyori Deep Dark",
    isDark: true,
    bg: "#121011",
    surface: "#1a1718",
    surface2: "#221e20",
    border: "#2f292b",
    borderStrong: "#4d4145",
    text: "#f3efee",
    text2: "#c9bebe",
    muted: "#a19396",
    accent: "#d47472",
    accentHover: "#e08684",
    accentSoft: "#261819",
    accentBorder: "#4e2d2e",
  },
  {
    id: "claude-dark",
    nameRu: "Claude Code Тёмная",
    nameEn: "Claude Code Dark",
    isDark: true,
    bg: "#161412",
    surface: "#1f1c19",
    surface2: "#282420",
    border: "#36302b",
    borderStrong: "#574c44",
    text: "#f3ece4",
    text2: "#cbbeb0",
    muted: "#a59789",
    accent: "#d97757",
    accentHover: "#e48869",
    accentSoft: "#2c1e18",
    accentBorder: "#5c392b",
  },
  {
    id: "claude-light",
    nameRu: "Claude Code Светлая",
    nameEn: "Claude Code Light",
    isDark: false,
    bg: "#f7f3ec",
    surface: "#fffdf9",
    surface2: "#efe9df",
    border: "#e2d9cb",
    borderStrong: "#bfb09b",
    text: "#231e18",
    text2: "#594e42",
    muted: "#6e6255",
    accent: "#9c4324",
    accentHover: "#83361b",
    accentSoft: "#faece6",
    accentBorder: "#ebcabd",
  },
  {
    id: "claude-terminal",
    nameRu: "Claude Terminal",
    nameEn: "Claude Terminal",
    isDark: true,
    bg: "#0f0e0d",
    surface: "#171513",
    surface2: "#211d1a",
    border: "#302924",
    borderStrong: "#52463c",
    text: "#f5e6d3",
    text2: "#cbb79f",
    muted: "#a3907b",
    accent: "#f59e0b",
    accentHover: "#fbbf24",
    accentSoft: "#291f0d",
    accentBorder: "#594119",
  },
  {
    id: "codex-dark",
    nameRu: "OpenAI Codex Тёмная",
    nameEn: "Codex Dark",
    isDark: true,
    bg: "#0d0f12",
    surface: "#14181d",
    surface2: "#1c2128",
    border: "#2a313b",
    borderStrong: "#465263",
    text: "#f0f4f8",
    text2: "#bac4d0",
    muted: "#929dad",
    accent: "#10a37f",
    accentHover: "#19b991",
    accentSoft: "#112822",
    accentBorder: "#1f5446",
  },
  {
    id: "codex-light",
    nameRu: "OpenAI Codex Светлая",
    nameEn: "Codex Light",
    isDark: false,
    bg: "#f7f8fa",
    surface: "#ffffff",
    surface2: "#eef1f5",
    border: "#dfe4ec",
    borderStrong: "#b3bfce",
    text: "#14181f",
    text2: "#475261",
    muted: "#5c6878",
    accent: "#087257",
    accentHover: "#065c46",
    accentSoft: "#e7f6f2",
    accentBorder: "#b7e2d6",
  },
  {
    id: "opencode-dark",
    nameRu: "OpenCode Graphite",
    nameEn: "OpenCode Dark",
    isDark: true,
    bg: "#111214",
    surface: "#181a1d",
    surface2: "#212428",
    border: "#2e3238",
    borderStrong: "#4c525d",
    text: "#eceff4",
    text2: "#b7bec9",
    muted: "#949ca9",
    accent: "#60a5fa",
    accentHover: "#7cb6fc",
    accentSoft: "#172233",
    accentBorder: "#29466e",
  },
  {
    id: "opencode-light",
    nameRu: "OpenCode Светлая",
    nameEn: "OpenCode Light",
    isDark: false,
    bg: "#f5f6f8",
    surface: "#ffffff",
    surface2: "#eceef2",
    border: "#dce0e7",
    borderStrong: "#b2bac8",
    text: "#181c22",
    text2: "#4c5460",
    muted: "#5e6673",
    accent: "#1d4ed8",
    accentHover: "#1e40af",
    accentSoft: "#eaf0fe",
    accentBorder: "#bfd2fc",
  },
  {
    id: "warm-paper",
    nameRu: "Светлая бумага",
    nameEn: "Warm Paper",
    isDark: false,
    bg: "#f4efe6",
    surface: "#fbf8f2",
    surface2: "#ebe3d5",
    border: "#ddd2c0",
    borderStrong: "#b6a68d",
    text: "#241f18",
    text2: "#574e41",
    muted: "#6b6153",
    accent: "#9f4d3b",
    accentHover: "#833d2e",
    accentSoft: "#f5e9e5",
    accentBorder: "#e1c0b8",
  },
  {
    id: "warm-graphite",
    nameRu: "Тёплый графит",
    nameEn: "Warm Graphite",
    isDark: true,
    bg: "#1b1a19",
    surface: "#242220",
    surface2: "#2d2a27",
    border: "#3d3935",
    borderStrong: "#5e5751",
    text: "#f1ede8",
    text2: "#c8c0b8",
    muted: "#a69c92",
    accent: "#d4845a",
    accentHover: "#e0966e",
    accentSoft: "#2d211a",
    accentBorder: "#593d2e",
  },
  {
    id: "tokyo-night",
    nameRu: "Токийская ночь",
    nameEn: "Tokyo Night",
    isDark: true,
    bg: "#16161e",
    surface: "#1a1b26",
    surface2: "#24283b",
    border: "#2f354d",
    borderStrong: "#4e567a",
    text: "#c0caf5",
    text2: "#9aa5ce",
    muted: "#8995c4",
    accent: "#7aa2f7",
    accentHover: "#89b4fa",
    accentSoft: "#1d243b",
    accentBorder: "#364678",
  },
  {
    id: "obsidian-glass",
    nameRu: "Обсидиановое стекло",
    nameEn: "Obsidian Glass",
    isDark: true,
    bg: "#090a0d",
    surface: "#12141a",
    surface2: "#1a1d26",
    border: "#272b38",
    borderStrong: "#454c63",
    text: "#f2f4fa",
    text2: "#b8bfd1",
    muted: "#8e97b2",
    accent: "#a78bfa",
    accentHover: "#b9a1fc",
    accentSoft: "#1f1b33",
    accentBorder: "#40356e",
  },
  {
    id: "nordic-ice",
    nameRu: "Скандинавский лёд",
    nameEn: "Nordic Ice",
    isDark: false,
    bg: "#eceff4",
    surface: "#f8fafc",
    surface2: "#e5e9f0",
    border: "#d8dee9",
    borderStrong: "#aeb9cc",
    text: "#2e3440",
    text2: "#4c566a",
    muted: "#59647a",
    accent: "#3c608a",
    accentHover: "#2f4e73",
    accentSoft: "#e9eff6",
    accentBorder: "#c4d3e6",
  },
  {
    id: "emerald-forest",
    nameRu: "Изумрудный лес",
    nameEn: "Emerald Forest",
    isDark: true,
    bg: "#0e1512",
    surface: "#141f1a",
    surface2: "#1c2b24",
    border: "#283d33",
    borderStrong: "#456858",
    text: "#e9f3ee",
    text2: "#b2cbc0",
    muted: "#8fb0a1",
    accent: "#34d399",
    accentHover: "#4adeaa",
    accentSoft: "#132921",
    accentBorder: "#245743",
  },
];

export const UI_STYLE_OPTIONS: { id: UiStyleId; labelRu: string; labelEn: string; descRu: string; descEn: string }[] = [
  {
    id: "antigravity",
    labelRu: "Antigravity Studio",
    labelEn: "Antigravity Studio",
    descRu: "Сбалансированные карточки, боковой холст и плавный контраст",
    descEn: "Balanced workspace cards, side canvas & crisp contrast",
  },
  {
    id: "claude",
    labelRu: "Claude Code",
    labelEn: "Claude Code",
    descRu: "Тёплый editorial-ритм без рамок на сообщениях пользователя",
    descEn: "Warm editorial layout with understated surfaces",
  },
  {
    id: "codex",
    labelRu: "OpenAI Codex",
    labelEn: "OpenAI Codex",
    descRu: "Чёткий инженерный режим с высокой плотностью кода",
    descEn: "Tight engineering surfaces built for heavy code & tool logs",
  },
  {
    id: "opencode",
    labelRu: "OpenCode CLI",
    labelEn: "OpenCode CLI",
    descRu: "Строгий моноширинный акцент и чёткие разделители",
    descEn: "Sharp monochrome accents with terminal-style borders",
  },
];

export const BG_GRADIENTS: { id: BgGradientId; labelRu: string; labelEn: string; css: string }[] = [
  { id: "none", labelRu: "Без градиента", labelEn: "Solid", css: "none" },
  {
    id: "warm-glow",
    labelRu: "Тёплый отблеск",
    labelEn: "Warm Glow",
    css: "radial-gradient(circle at 80% 10%, rgba(178,76,74,0.14), transparent 48%), radial-gradient(circle at 12% 90%, rgba(217,119,87,0.10), transparent 42%)",
  },
  {
    id: "northern-mist",
    labelRu: "Северный туман",
    labelEn: "Northern Mist",
    css: "radial-gradient(circle at 20% 15%, rgba(94,129,172,0.16), transparent 52%), radial-gradient(circle at 85% 80%, rgba(16,163,127,0.10), transparent 45%)",
  },
  {
    id: "crimson-aurora",
    labelRu: "Рубиновая аврора",
    labelEn: "Crimson Aurora",
    css: "linear-gradient(135deg, rgba(178,76,74,0.12) 0%, transparent 45%, rgba(122,162,247,0.10) 100%)",
  },
  {
    id: "midnight-grid",
    labelRu: "Студийная сетка",
    labelEn: "Studio Grid",
    css: "radial-gradient(circle at 50% 0%, rgba(56,189,248,0.12), transparent 55%)",
  },
];

export const CORNER_PRESETS: { value: 0 | 6 | 12 | 16 | 24; labelRu: string; labelEn: string }[] = [
  { value: 0, labelRu: "Острые (0px)", labelEn: "Sharp (0px)" },
  { value: 6, labelRu: "Чёткие (6px)", labelEn: "Crisp (6px)" },
  { value: 12, labelRu: "Баланс (12px)", labelEn: "Balanced (12px)" },
  { value: 16, labelRu: "Мягкие (16px)", labelEn: "Soft (16px)" },
  { value: 24, labelRu: "Капсула (24px)", labelEn: "Pill (24px)" },
];

export function fontStack(choice: FontChoice): string {
  if (choice === "inter") return 'var(--font-inter), "Inter", sans-serif';
  if (choice === "mono") return 'var(--font-mono), "JetBrains Mono", monospace';
  if (choice === "system") return '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
  return 'var(--font-ibm), "IBM Plex Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
}

function normalizeHex(hex: string): string | null {
  const clean = hex.trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{3}$/.test(clean)) {
    return clean
      .split("")
      .map((ch) => ch + ch)
      .join("");
  }
  if (/^[0-9a-fA-F]{6}$/.test(clean)) return clean;
  return null;
}

export function hexRelativeLuminance(hex: string): number | null {
  const clean = normalizeHex(hex);
  if (!clean) return null;
  const linearize = (v: number) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  };
  const r = linearize(parseInt(clean.slice(0, 2), 16));
  const g = linearize(parseInt(clean.slice(2, 4), 16));
  const b = linearize(parseInt(clean.slice(4, 6), 16));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function onAccentColor(hex: string): string {
  const L = hexRelativeLuminance(hex);
  if (L === null) return "#ffffff";
  const darkL = 0.00651; // relative luminance of #111318
  const contrastDark = (L + 0.05) / (darkL + 0.05);
  const contrastLight = 1.05 / (L + 0.05);
  return contrastDark > contrastLight ? "#111318" : "#ffffff";
}

function hexToRgb(hex: string): string | null {
  const clean = normalizeHex(hex);
  if (!clean) return null;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `${r}, ${g}, ${b}`;
}

export interface RudexDomInput {
  themePreset: string;
  customBg: string;
  customSurface: string;
  customText: string;
  customAccent: string;
  uiStyle: UiStyleId;
  cornerRadius: number;
  bgGradient: BgGradientId;
  wallpaperUrl: string;
  glassBlur: number;
  surfaceOpacity: number;
  uiFont: FontChoice;
  chatFont: FontChoice;
  codeFont: FontChoice;
  fontSize: number;
  zenMode: boolean;
}

export function applyRudexDomTheme(input: RudexDomInput, resolvedNextTheme?: string): boolean {
  const root = document.documentElement;
  const systemDark =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches;
  const resolvedDark = resolvedNextTheme === "dark" || (resolvedNextTheme !== "light" && systemDark);
  let presetId = input.themePreset;
  if (presetId === "auto" || !presetId) {
    presetId = resolvedDark ? "miyori-dark" : "miyori-light";
  }

  let vars: RudexThemeDef | undefined = RUDEX_THEMES.find((t) => t.id === presetId);
  if (presetId === "custom") {
    const surfLum = hexRelativeLuminance(input.customSurface);
    const bgLum = hexRelativeLuminance(input.customBg);
    const effectiveLum = surfLum ?? bgLum;
    const isDark = effectiveLum !== null ? effectiveLum < 0.35 : resolvedDark;
    vars = {
      ...(isDark ? RUDEX_THEMES[1] : RUDEX_THEMES[0]),
      id: "custom",
      bg: input.customBg || (isDark ? "#121011" : "#faf9f7"),
      surface: input.customSurface || (isDark ? "#1a1718" : "#ffffff"),
      text: input.customText || (isDark ? "#f3efee" : "#1b1717"),
      accent: input.customAccent || "#b24c4a",
      accentHover: input.customAccent || "#963937",
      isDark,
    };
  }
  if (!vars) {
    vars = resolvedNextTheme === "dark" ? RUDEX_THEMES[1] : RUDEX_THEMES[0];
  }

  root.classList.toggle("dark", vars.isDark);
  root.setAttribute("data-ui-style", input.uiStyle);
  root.setAttribute("data-zen", input.zenMode ? "1" : "0");

  const opacityFrac = Math.min(100, Math.max(70, input.surfaceOpacity)) / 100;
  const surfRgb = hexToRgb(vars.surface);
  const surfVal = opacityFrac < 0.99 && surfRgb ? `rgba(${surfRgb}, ${opacityFrac.toFixed(2)})` : vars.surface;

  root.style.setProperty("--bg", vars.bg);
  root.style.setProperty("--surface", surfVal);
  root.style.setProperty("--surface-2", vars.surface2);
  root.style.setProperty("--border", vars.border);
  root.style.setProperty("--border-strong", vars.borderStrong);
  root.style.setProperty("--text", vars.text);
  root.style.setProperty("--text-2", vars.text2);
  root.style.setProperty("--muted", vars.muted);
  root.style.setProperty("--accent", vars.accent);
  root.style.setProperty("--accent-hover", vars.accentHover);
  root.style.setProperty("--accent-soft", vars.accentSoft);
  root.style.setProperty("--accent-border", vars.accentBorder);
  root.style.setProperty("--on-accent", onAccentColor(vars.accent));
  const okColor = vars.isDark ? "#4ade80" : "#1f7a53";
  const warnColor = vars.isDark ? "#f59e0b" : "#8f5608";
  const dangerColor = vars.isDark ? "#f87171" : "#b91c1c";
  root.style.setProperty("--ok", okColor);
  root.style.setProperty("--on-ok", onAccentColor(okColor));
  root.style.setProperty("--warn", warnColor);
  root.style.setProperty("--danger", dangerColor);
  root.style.setProperty("--on-danger", onAccentColor(dangerColor));

  root.style.setProperty("--miyori-radius", `${input.cornerRadius}px`);
  root.style.setProperty("--miyori-blur", `${Math.max(0, input.glassBlur)}px`);
  root.style.setProperty("--miyori-font", fontStack(input.uiFont));
  root.style.setProperty("--miyori-chat-font", fontStack(input.chatFont));
  root.style.setProperty("--miyori-code-font", fontStack(input.codeFont));
  root.style.setProperty("--miyori-font-size", `${input.fontSize}px`);

  const grad = BG_GRADIENTS.find((g) => g.id === input.bgGradient)?.css || "none";
  if (input.wallpaperUrl && /^(https?:\/\/|data:image\/)/i.test(input.wallpaperUrl.trim())) {
    const cleanUrl = input.wallpaperUrl.trim().replace(/["'()]/g, "");
    const overlay = vars.isDark ? "rgba(10,10,14,0.72)" : "rgba(250,249,247,0.78)";
    root.style.setProperty("--miyori-bg-image", `linear-gradient(${overlay}, ${overlay}), url("${cleanUrl}")`);
  } else {
    root.style.setProperty("--miyori-bg-image", grad);
  }
  return vars.isDark;
}
