import type { PrefsData } from "@/store/prefs";

export interface BuiltinPreset {
  id: string;
  nameRu: string;
  nameEn: string;
  descRu: string;
  descEn: string;
  badges: string[];
  accentHex: string;
  bgHex: string;
  patch: Partial<PrefsData>;
}

export const STARTER_PRESETS: BuiltinPreset[] = [
  {
    id: "preset-1c-engineer",
    nameRu: "Инженер 1С и аналитика БД",
    nameEn: "1C & Data Analyst",
    descRu: "Строгий корпоративный тон, низкая температура для точных OData/SQL-запросов, панель телеметрии слева.",
    descEn: "Structured 1C tone, low temperature for accurate queries, docked server HUD.",
    badges: ["Codex Светлая", "1C Корп.", "Temp 0.2", "Автопилот"],
    accentHex: "#0e9070",
    bgHex: "#f7f8fa",
    patch: {
      themePreset: "codex-light",
      uiStyle: "codex",
      cornerRadius: 12,
      bgGradient: "none",
      defaultTone: "business_1c",
      temperature: 0.2,
      topP: 0.9,
      permissionMode: "auto",
      telemetryHudEnabled: true,
      telemetryHudMode: "docked",
    },
  },
  {
    id: "preset-hardcore-dev",
    nameRu: "Разработка кода (Hardcore Dev)",
    nameEn: "Hardcore Code Dev",
    descRu: "Тёмная тема Tokyo Night, макет Codex, включённое мышление и высокое усилие для сложного рефакторинга.",
    descEn: "Tokyo Night dark palette, Codex layout, thinking enabled with high effort.",
    badges: ["Токийская ночь", "Codex", "Мышление ВКЛ", "Temp 0.3"],
    accentHex: "#7aa2f7",
    bgHex: "#16161e",
    patch: {
      themePreset: "tokyo-night",
      uiStyle: "codex",
      cornerRadius: 12,
      bgGradient: "midnight-grid",
      defaultTone: "technical",
      thinking: true,
      effort: "high",
      temperature: 0.3,
      topP: 0.92,
      permissionMode: "auto",
    },
  },
  {
    id: "preset-safe-audit",
    nameRu: "Безопасный аудит и документы",
    nameEn: "Safe Read-Only Audit",
    descRu: "Спокойный скандинавский стиль Claude и режим «Только чтение»: агент не сможет менять файлы или запускать shell.",
    descEn: "Calm Nordic layout in Read-Only mode: blocks shell & file writes cleanly.",
    badges: ["Скандинавский лёд", "Claude", "🔒 Read-Only", "Temp 0.2"],
    accentHex: "#5e81ac",
    bgHex: "#eceff4",
    patch: {
      themePreset: "nordic-ice",
      uiStyle: "claude",
      cornerRadius: 16,
      bgGradient: "none",
      defaultTone: "formal",
      temperature: 0.2,
      permissionMode: "safe_read",
    },
  },
  {
    id: "preset-media-gpu2",
    nameRu: "Медиа-креатор и дизайн (GPU 2)",
    nameEn: "Media & Design Creator",
    descRu: "Стеклянное оформление Obsidian Glass, выразительный стиль общения и повышенная креативность для ComfyUI.",
    descEn: "Obsidian Glass aesthetic, expressive tone and higher temperature for media briefs.",
    badges: ["Обсидиан", "Аврора", "Креативный", "Temp 0.85"],
    accentHex: "#a78bfa",
    bgHex: "#090a0d",
    patch: {
      themePreset: "obsidian-glass",
      uiStyle: "antigravity",
      cornerRadius: 24,
      bgGradient: "northern-mist",
      glassBlur: 10,
      surfaceOpacity: 88,
      defaultTone: "creative",
      temperature: 0.85,
      topP: 0.96,
      permissionMode: "auto",
    },
  },
  {
    id: "preset-clean-focus",
    nameRu: "Чистый фокус (Минимализм)",
    nameEn: "Minimalist Focus",
    descRu: "Узкая читаемая колонка 680px, мягкий фон Claude Светлая, краткие ответы без лишней телеметрии.",
    descEn: "Narrow 680px reading column, Claude Light surface, concise replies without extra telemetry.",
    badges: ["Claude Светлая", "680px", "Краткий", "Тихий UI"],
    accentHex: "#c96442",
    bgHex: "#f7f3ec",
    patch: {
      themePreset: "claude-light",
      uiStyle: "claude",
      cornerRadius: 16,
      chatWidth: 680,
      bgGradient: "none",
      defaultTone: "concise",
      showTelemetry: false,
      telemetryHudEnabled: false,
      temperature: 0.5,
    },
  },
  {
    id: "preset-night-terminal",
    nameRu: "Ночной терминал (OpenCode)",
    nameEn: "Night Terminal",
    descRu: "Контрастный терминальный шрифт JetBrains Mono, макет OpenCode и плавающий HUD телеметрии.",
    descEn: "High-contrast terminal typography with OpenCode layout and floating telemetry HUD.",
    badges: ["Claude Terminal", "OpenCode", "JetBrains Mono", "HUD Плавающий"],
    accentHex: "#f59e0b",
    bgHex: "#0f0e0d",
    patch: {
      themePreset: "claude-terminal",
      uiStyle: "opencode",
      cornerRadius: 6,
      chatFont: "mono",
      bgGradient: "warm-glow",
      defaultTone: "technical",
      temperature: 0.4,
      telemetryHudEnabled: true,
      telemetryHudMode: "floating",
      permissionMode: "auto",
    },
  },
];
