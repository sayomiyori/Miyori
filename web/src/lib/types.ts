export type ThemeMode = "light" | "dark" | "system";
export type AccentTone = "crimson" | "rose" | "terracotta" | "graphite";
export type FontChoice = "ibm" | "inter" | "system" | "mono";
export type TonePreset = "balanced" | "concise" | "technical" | "business_1c" | "creative";

export interface ModelCard {
  id: string;
  label: string;
  backend: string;
  gpus: number[];
  port: number | null;
  online: boolean;
  running: boolean;
  vram_mib: number | null;
  n_ctx: number | null;
  context: { default: number; max: number };
  roles: string[];
  note: string;
  kv_quant?: string | null;
  vision_quant?: string | null;
  drafter?: string | null;
}

export interface GpuInfo {
  index: number;
  name: string;
  used_mib: number;
  total_mib: number;
}

export interface ProjectItem {
  id: string;
  name: string;
  description: string;
  instructions: string;
  tone: TonePreset;
  created: number;
  updated: number;
}

export interface MemoryItem {
  id: string;
  scope: string;
  content: string;
  enabled: boolean;
  created: number;
  updated: number;
}

export interface SessionSummary {
  id: string;
  title: string;
  model: string;
  updated: number;
  project_id: string;
  tone: TonePreset | string;
}

export interface MediaItem {
  name: string;
  kind: "image" | "video";
  size: number;
  mtime: number;
  url: string;
}

export interface UsageStats {
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
  prompt_tokens_details?: { cached_tokens?: number };
}

export interface ToolStep {
  id: string;
  name: string;
  argsText?: string;
  resultText?: string;
  ok?: boolean;
  pinned?: boolean;
}

export interface CompactionEvent {
  mode: "auto" | "manual" | string;
  tier: "mask" | "summary" | string;
  before_tokens: number;
  after_tokens: number;
  masked_tools?: number;
  saved_memories?: { id: string; scope: string; content: string }[];
  summary_preview?: string;
}

export interface UiChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  text: string;
  images?: string[];
  reasoning?: string;
  tools?: ToolStep[];
  usage?: UsageStats;
  wall_s?: number;
  tok_s?: number;
  memories?: { id: string; scope: string; content: string }[];
  compaction?: CompactionEvent;
  error?: string;
  statusNote?: string;
}
