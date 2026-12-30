import type { EffortLevel, TonePreset, UiLang } from "./types";

const catalogStages: Record<string, [string, string]> = {
  status: ["Проверка модели", "Checking model"],
  rules: ["Разбор условий", "Reading filters"],
  model: ["Ожидание модели", "Waiting for model"],
  tool: ["Вызов инструмента", "Calling tool"],
  eis: ["Проверка в ЕИС", "Checking EIS"],
  render: ["Подготовка ответа", "Preparing reply"],
};

export function catalogStageLabel(stage: string | undefined, ru: boolean) {
  return stage ? catalogStages[stage]?.[ru ? 0 : 1] : undefined;
}

const RU = {
  appName: "Miyori Studio",
  newChat: "Новый чат",
  navChat: "Чат",
  navCreate: "Медиа-студия",
  navMemory: "Память",
  navModels: "Модели и GPU",
  projectsTitle: "Проекты",
  createNewProjectTooltip: "Создать новый проект",
  menuNewProject: "Новый проект",
  menuRemoteHost: "SSH-хост...",
  recentThreads: "Недавние чаты",
  searchChats: "Поиск чатов...",
  noThreadsYet: "Пока нет диалогов",
  noProjectsYet: "Проектов пока нет",
  allThreads: "Все чаты",
  newThreadTitle: "Новый диалог",
  openMenu: "Открыть меню",
  closeNav: "Закрыть панель",
  lightMode: "Светлая",
  darkMode: "Тёмная",
  customizeBtn: "Студия",
  logoutBtn: "Выйти",
  compactBtn: "Сжать",
  compactingBtn: "Сжатие…",
  exportMdBtn: "Экспорт .md",
  filesDrawerBtn: "Файлы и превью",
  zenEnterBtn: "Дзен",
  zenExitBtn: "Выйти из Дзен (Ctrl+Alt+H)",
  heroBadgeDefault: "Контекст 512K на GPU 0 seppia + Vision",
  heroSubtitle: "Локальная среда Qwen4-35B-A3B с 1C, Obscura, GPU 2 и автономной сборкой проектов",
  composerPlaceholder: "Напишите Miyori… (вставьте фото, перетащите файл или введите / для команд)",
  attachImage: "Прикрепить фото (GPU 0 Vision)",
  annotateImage: "Разметить",
  voiceStart: "Голосовой ввод",
  voiceStop: "Остановить запись",
  voiceUnsupported: "Голосовой ввод не поддерживается в этом браузере",
  thinkingLabel: "Мышление",
  thinkingOnTitle: "Мышление включено (показывает рассуждения <think>)",
  thinkingOffTitle: "Мышление выключено (максимальная скорость)",
  thinkingAlwaysLabel: "Всегда думает",
  thinkingAlwaysTitle: "Эта модель всегда использует режим мышления — отключить нельзя",
  effortLabel: "Усилие",
  effortLow: "Низкое",
  effortMedium: "Среднее",
  effortHigh: "Высокое",
  effortMax: "Макс",
  historyBtn: "История",
  historyEmpty: "История промптов пуста",
  queueBtn: "В очередь",
  queuedBadge: "В очереди",
  sendBtn: "Отправить",
  stopBtn: "Стоп",
  scrollLatest: "Вниз",
  workingStatus: "Выполняю…",
  connectingStatus: "Подключение к модели…",
  thinkingChars: "Мышление",
  toolStepSingular: "шаг",
  toolStepFew: "шага",
  toolStepMany: "шагов",
  toolLatest: "последний",
  copy: "Копировать",
  copied: "Скопировано",
  toCanvas: "В Холст",
  editResend: "Вставить в ввод",
  regenerate: "Повторить",
  pinMemory: "В Память",
  pinnedToMemory: "Сохранено в Память",
  openProjectFilesCard: "Открыть файлы проекта / Превью (.html · .zip)",
  orchestratorActive: "Оркестратор",
  memoryCount: "Память",
  emptyResponse: "(пустой ответ)",
  suggestions: [
    "Собери одностраничный сайт-калькулятор в index.html и проверь результат",
    "Проверь статус GPU, моделей и свободной памяти VRAM",
    "Проверь подключение к 1C MCP и список доступных сущностей",
    "Помоги составить промпт и параметры генерации для GPU 2",
  ],
  loginTitle: "Вход в Miyori Studio",
  loginSubtitle: "Войдите под своим аккаунтом — ваши сессии, проекты и настройки синхронизируются на всех устройствах.",
  loginUsername: "Логин",
  loginPassword: "Пароль",
  loginSubmit: "Войти",
  loginSigningIn: "Вход…",
  loginError: "Неверный логин или пароль",
} as const;

const EN: Record<keyof typeof RU, string | readonly string[]> = {
  appName: "Miyori Studio",
  newChat: "New chat",
  navChat: "Chat",
  navCreate: "Media Studio",
  navMemory: "Memory",
  navModels: "Models & VRAM",
  projectsTitle: "Projects",
  createNewProjectTooltip: "Create new project",
  menuNewProject: "New project",
  menuRemoteHost: "SSH host...",
  recentThreads: "Recent chats",
  searchChats: "Search chats...",
  noThreadsYet: "No threads yet",
  noProjectsYet: "No projects yet",
  allThreads: "All chats",
  newThreadTitle: "New Thread",
  openMenu: "Open menu",
  closeNav: "Close panel",
  lightMode: "Light",
  darkMode: "Dark",
  customizeBtn: "Studio",
  logoutBtn: "Sign out",
  compactBtn: "Compact",
  compactingBtn: "Compacting…",
  exportMdBtn: "Export .md",
  filesDrawerBtn: "Files & Preview",
  zenEnterBtn: "Zen",
  zenExitBtn: "Exit Zen (Ctrl+Alt+H)",
  heroBadgeDefault: "512K context on GPU 0 seppia + Vision",
  heroSubtitle: "Local Qwen4-35B-A3B workspace with 1C, Obscura, GPU 2 & Autonomous Project Builder",
  composerPlaceholder: "Message Miyori… (paste image, drop file, or type / for commands)",
  attachImage: "Attach image (GPU 0 Vision)",
  annotateImage: "Annotate",
  voiceStart: "Voice dictation",
  voiceStop: "Stop dictation",
  voiceUnsupported: "Voice dictation is not supported in this browser",
  thinkingLabel: "Thinking",
  thinkingOnTitle: "Thinking enabled (shows reasoning trace)",
  thinkingOffTitle: "Thinking disabled (fastest latency)",
  thinkingAlwaysLabel: "Always thinks",
  thinkingAlwaysTitle: "This model always thinks and cannot disable thinking",
  effortLabel: "Effort",
  effortLow: "Low",
  effortMedium: "Medium",
  effortHigh: "High",
  effortMax: "Max",
  historyBtn: "History",
  historyEmpty: "Prompt history is empty",
  queueBtn: "Queue",
  queuedBadge: "Queued",
  sendBtn: "Send",
  stopBtn: "Stop",
  scrollLatest: "Latest",
  workingStatus: "Working…",
  connectingStatus: "Connecting…",
  thinkingChars: "Thinking",
  toolStepSingular: "step",
  toolStepFew: "steps",
  toolStepMany: "steps",
  toolLatest: "latest",
  copy: "Copy",
  copied: "Copied",
  toCanvas: "Open Canvas",
  editResend: "Copy to input",
  regenerate: "Regenerate",
  pinMemory: "Pin Memory",
  pinnedToMemory: "Pinned to Memory",
  openProjectFilesCard: "Open Project Files / Live Preview (.html · .zip)",
  orchestratorActive: "Orchestrator",
  memoryCount: "Memory",
  emptyResponse: "(empty response)",
  suggestions: [
    "Build an interactive calculator app in index.html + style.css and verify it",
    "Check workspace files and active GPU VRAM status",
    "Inspect 1C MCP connection status and available entities",
    "Help me prepare a ComfyUI image workflow prompt for GPU 2",
  ],
  loginTitle: "Sign in to Miyori Studio",
  loginSubtitle: "Your chats, projects, memories, and customization stay isolated and synced to your account.",
  loginUsername: "Username",
  loginPassword: "Password",
  loginSubmit: "Sign in",
  loginSigningIn: "Signing in…",
  loginError: "Invalid username or password",
};

export function dict(lang: UiLang) {
  return lang === "en" ? EN : RU;
}

export function pluralSteps(n: number, lang: UiLang): string {
  if (lang === "en") return n === 1 ? "step" : "steps";
  const m10 = n % 10;
  const m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return "шаг";
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return "шага";
  return "шагов";
}

export function toneLabel(tone: TonePreset | string, lang: UiLang): string {
  const ruMap: Record<string, string> = {
    balanced: "Сбалансированное",
    warm: "Тёплое и дружелюбное",
    concise: "Лаконичное и прямое",
    formal: "Строгое деловое",
    mentor: "Подробный наставник",
    witty: "Живое с лёгкой иронией",
    technical: "Инженерное точное",
    business_1c: "Корпоративное 1С",
    creative: "Выразительное творческое",
  };
  const enMap: Record<string, string> = {
    balanced: "Balanced",
    warm: "Warm & Friendly",
    concise: "Concise & Direct",
    formal: "Formal Business",
    mentor: "Patient Mentor",
    witty: "Lively & Witty",
    technical: "Engineering",
    business_1c: "1C Corporate",
    creative: "Creative",
  };
  return (lang === "en" ? enMap : ruMap)[tone] || tone;
}

export function effortLabel(effort: EffortLevel, lang: UiLang): string {
  const t = dict(lang);
  if (effort === "low") return String(t.effortLow);
  if (effort === "high") return String(t.effortHigh);
  if (effort === "max") return String(t.effortMax);
  return String(t.effortMedium);
}

export function humanToolName(raw: string, lang: UiLang = "ru"): string {
  if (!raw) return lang === "en" ? "Tool" : "Инструмент";
  if (raw.startsWith("mcp__browser-fast__")) return "Obscura: " + raw.slice(19);
  if (raw.startsWith("mcp__docs__")) return (lang === "en" ? "Docs: " : "Документы: ") + raw.slice(11);
  if (raw.startsWith("mcp__comfy__")) return "ComfyUI GPU 2: " + raw.slice(12);
  if (raw.startsWith("mcp__onec__")) return "1C: " + raw.slice(11);
  if (raw.startsWith("mcp__")) {
    const parts = raw.slice(5).split("__");
    return parts.length >= 2 ? `${parts[0]}: ${parts.slice(1).join("__")}` : raw;
  }
  const ruMap: Record<string, string> = {
    shell: "Команда Shell",
    read_file: "Чтение файла",
    write_file: "Запись файла",
    edit_file: "Правка файла",
    list_dir: "Список папки",
    grep: "Поиск по коду",
    http_fetch: "HTTP-запрос",
    web_search: "Поиск в сети",
    model_list: "Список моделей",
    gpu_status: "Статус GPU",
    skill_list: "Индекс навыков",
    skill_read: "Чтение навыка",
    ctx_search: "Поиск FTS5 контекста",
    ctx_index: "Индексация FTS5",
    ctx_stats: "Статистика FTS5",
    ask_model: "Запрос другой модели",
    auto_review: "Авто-ревью",
    delegate_to_local_agent: "Субагент GPU 0",
  };
  const enMap: Record<string, string> = {
    shell: "Shell",
    read_file: "Read file",
    write_file: "Write file",
    edit_file: "Edit file",
    list_dir: "List directory",
    grep: "Search code",
    http_fetch: "HTTP fetch",
    web_search: "Web search",
    model_list: "List models",
    gpu_status: "GPU status",
    skill_list: "Skills index",
    skill_read: "Read skill",
    ctx_search: "FTS5 Context Search",
    ctx_index: "FTS5 Index Source",
    ctx_stats: "FTS5 Savings Stats",
    ask_model: "Ask model",
    auto_review: "Auto-Review",
    delegate_to_local_agent: "GPU 0 Subagent",
  };
  return (lang === "en" ? enMap : ruMap)[raw] || raw;
}
