export type UiLang = "ru" | "en";
export type ThemeMode = "light" | "dark" | "system";
export type AccentTone = "crimson" | "rose" | "terracotta" | "graphite";
export type FontChoice = "ibm" | "inter" | "system" | "mono";
export type EffortLevel = "low" | "medium" | "high" | "max";
export type ThinkingMode = "toggle" | "always" | "none";
export type AccountPromptProfile = "auto" | "team" | "engineering";
export type UiStyleId = "antigravity" | "claude" | "codex" | "opencode";
export type BgGradientId = "none" | "warm-glow" | "northern-mist" | "crimson-aurora" | "midnight-grid";
export type TonePreset =
  | "balanced"
  | "warm"
  | "concise"
  | "formal"
  | "mentor"
  | "witty"
  | "technical"
  | "business_1c"
  | "creative";

export interface AgentTraits {
  warmth: "restrained" | "default" | "warm";
  brevity: "short" | "balanced" | "detailed";
  structure: "prose" | "balanced" | "lists";
  emoji: "none" | "rare" | "moderate";
}

export interface AuthUser {
  username: string;
  eis_catalog?: string;
  role: "admin" | "member" | string;
  display_name: string;
  prefs: Record<string, unknown>;
}

export interface AccountEntry {
  username: string;
  role: string;
  display_name: string;
  created: number;
  updated: number;
}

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
  group?: string;
  group_label?: string;
  badge?: string;
  recommended?: boolean;
  startable?: boolean;
  kv_quant?: string | null;
  vision_quant?: string | null;
  drafter?: string | null;
  thinking_mode?: ThinkingMode;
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
  kind?: "local" | "remote";
  workspace_path?: string;
  ssh_host?: string;
  owner?: string;
  created: number;
  updated: number;
}

export interface FsDirEntry {
  name: string;
  path: string;
}

export interface FsBrowseResult {
  ok: boolean;
  kind: "local" | "remote";
  ssh_host?: string;
  current: string;
  parent: string;
  dirs: FsDirEntry[];
}

export interface WorkspaceFileEntry {
  path: string;
  size: number;
  mtime: number;
}

export interface WorkspaceFilesResult {
  ok: boolean;
  root: string;
  files: WorkspaceFileEntry[];
  entry_html: string;
  preview_token: string;
  project_id?: string;
  preview_user?: string;
  error?: string;
}

export interface ArtifactItem {
  title: string;
  language: string;
  content: string;
}

export interface MemoryItem {
  id: string;
  scope: string;
  category?: string;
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
  owner?: string;
}

export interface MediaItem {
  name: string;
  kind: "image" | "video";
  size: number;
  mtime: number;
  url: string;
  result_type?: "image" | "video" | "upscale" | "studio2k" | "legacy";
}

export type StudioFlowTrack =
  | "dat2_iclight_studio"
  | "dat2_bf16"
  | "realplksr"
  | "kandinsky_hybrid";

export interface StudioFlowStatus {
  ok: boolean;
  online: boolean;
  worker_url: string;
  tracks?: string[];
  loaded_track?: string | null;
  loaded_matting?: string | null;
  device?: string;
  studioflow_dir?: string | null;
  error?: string;
}

export interface StudioFlowResultItem {
  source: string;
  name: string;
  url: string;
  src_size?: number[];
  out_size?: number[];
  elapsed_sec?: number;
  mean_delta_e?: number;
  max_delta_e?: number;
  deskew_angle_deg?: number;
  bytes?: number;
  device?: string;
}

export interface StudioFlowResponse {
  ok: boolean;
  track: StudioFlowTrack;
  items: StudioFlowResultItem[];
  error?: string;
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

export interface ProviderPreset {
  label: string;
  base: string;
  protocol: "openai" | "anthropic";
  models: string[];
  context_max: number;
}

export interface ProviderItem {
  id: string;
  kind: string;
  label: string;
  base: string;
  protocol: "openai" | "anthropic" | string;
  models: string[];
  enabled: boolean;
  context_max: number;
  has_key: boolean;
  masked_key: string;
}

export interface ProvidersState {
  providers: ProviderItem[];
  orchestrator_model: string;
  orchestrator_enabled: boolean;
  review_model?: string;
  presets: Record<string, ProviderPreset>;
}

export interface ChatAttachment {
  name: string;
  saved_name: string;
  kind: "video" | "image" | "audio" | "document";
  workspace_path: string;
  rel_path: string;
  mime: string;
  size: number;
  preview_url?: string;
}

export interface CatalogReply {
  trace_id: string;
  extractor: "rules" | "model";
  filters?: {
    city?: "simferopol" | "sevastopol";
    model?: string;
    oz?: number;
    max_rub?: number;
    weight_kg?: number;
    usage?: "bag";
  };
}

export interface UiChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  text: string;
  images?: string[];
  attachments?: ChatAttachment[];
  reasoning?: string;
  tools?: ToolStep[];
  usage?: UsageStats;
  wall_s?: number;
  tok_s?: number;
  orchestrator?: string;
  memories?: { id: string; scope: string; content: string }[];
  compaction?: CompactionEvent;
  error?: string;
  stepLimitReached?: boolean;
  statusNote?: string;
  traceId?: string;
  stage?: string;
  catalog?: CatalogReply;
  turnStep?: { current: number; limit: number };
}

export type PermissionMode = "auto" | "ask" | "safe_read" | "no_shell";
export type SendKeyMode = "enter" | "ctrl_enter";
export type TelemetryHudMode = "docked" | "floating";
export type AgentMode = "direct" | "orchestrator" | "auto_review";
export type AutoReviewTrigger = "after_edits" | "always";

export interface ModelRuntimeMetrics {
  model: string;
  protocol: string;
  prompt_tokens: number;
  generated_tokens: number;
  cached_tokens: number;
  context_max: number;
  ttft_s: number;
  decode_tok_s: number;
  wall_s: number;
  ts: number;
  tps_history: { ts: number; tps: number; ttft_s: number }[];
}

export interface PendingApproval {
  id: string;
  turn_id: string;
  session_id: string;
  tool: string;
  risk: "write" | "dangerous" | string;
  args_preview: string;
  args_full?: string;
  args_truncated?: boolean;
  args_sha256?: string;
  created: number;
  expires: number;
}

export interface TelemetryGpu {
  index: number;
  name: string;
  util_pct: number | null;
  used_mib: number;
  total_mib: number;
  temp_c: number | null;
  power_w: number | null;
  power_limit_w: number | null;
}

export interface CtxVaultStats {
  ok: boolean;
  sources: number;
  chunks: number;
  raw_bytes: number;
  context_bytes: number;
  saved_bytes: number;
  saved_pct: number;
}

export interface TelemetrySnapshot {
  ts: number;
  hostname: string;
  platform: string;
  engine: {
    online: boolean;
    model: string;
    model_id?: string;
    backend: string;
    precision: string;
    has_vision: boolean;
    drafter: { kind: string; min_confidence: number | null };
    kv: { format: string; bytes: number; used_tokens: number; max_tokens: number };
    queue: { running: number; waiting: number; max_queue: number };
    last_request: {
      prompt_tokens: number;
      reused_tokens: number;
      generated_tokens: number;
      prefill_s: number;
      decode_s: number;
      ttft_s: number;
      prefill_tok_s: number;
      decode_tok_s: number;
      spec_tokens_per_round: number;
    };
  };
  gpus: TelemetryGpu[];
  system: {
    cpu_name: string;
    cpu_pct: number | null;
    ram_used_bytes: number;
    ram_total_bytes: number;
    swap_used_bytes: number;
    swap_total_bytes: number;
    disk: { path: string; used_bytes: number; total_bytes: number; free_bytes: number } | null;
  };
  ctx_vault: CtxVaultStats;
  regression?: {
    baseline_tps: number;
    current_tps: number;
    regression_pct: number;
    threshold_pct: number;
    alert: boolean;
  };
  models_metrics?: Record<string, ModelRuntimeMetrics>;
}

export interface TelemetrySample {
  time: string;
  ts: number;
  tps: number;
  ttftMs: number;
  gpuUtilPct: Record<number, number | null>;
  cpuPct: number;
  ramPct: number;
  kvPct: number;
  modelId?: string;
}

export interface LiveStreamStats {
  active: boolean;
  tps: number;
  tokens: number;
  ttftS: number | null;
  elapsedS: number;
  modelId?: string;
  modelLabel?: string;
}

export interface ToolDescriptor {
  name: string;
  description: string;
  category: string;
  source: string;
}

export interface McpServerSnapshot {
  name: string;
  transport: string;
  endpoint: string;
  initialized: boolean;
  tools_count: number;
  tools_sha256?: string;
  schema_drift?: boolean;
  schema_drift_sha256?: string;
  circuit_state: "closed" | "open" | "half_open" | string;
  consecutive_failures: number;
  cb_threshold: number;
  cb_cooldown_s: number;
  retry_after_s: number;
  total_calls: number;
  total_errors: number;
  last_error: string;
  last_ok_ts: number | null;
  last_err_ts: number | null;
  last_probe_ts: number | null;
  last_probe_ok: boolean | null;
  last_probe_ms: number | null;
  probe_ok?: boolean;
  probe_error?: string;
}

export interface McpCallLogEntry {
  ts: number;
  server: string;
  tool: string;
  ok: boolean;
  status: string;
  latency_ms: number;
  error: string;
  args: unknown;
}

export interface ToolsCatalogResponse {
  tools: ToolDescriptor[];
  mcp: {
    servers: string[];
    tools: number;
    errors: string[];
    configured: string[];
  };
  mcp_health?: McpServerSnapshot[];
}

export interface SkillEntry {
  name: string;
  slug: string;
  description: string;
  plugin?: string;
  enabled?: boolean;
  body: string;
  editable: boolean;
}

export interface PluginEntry {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  skills_count: number;
  mcp_servers?: string[];
}

export interface McpCatalogEntry {
  name: string;
  transport: string;
  purpose: string;
  plugin?: string;
  enabled: boolean;
  available: boolean;
  unsupported_platform?: string;
  env_required?: string[];
  active: boolean;
  tools_count: number;
  circuit_state?: string;
}

export interface PromptCatalogResponse {
  ok: boolean;
  account_profiles: Record<
    string,
    { id: string; label_ru: string; label_en: string; prompt: string; server_override: string }
  >;
  builtin_adapters: Record<string, { label: string; prompt: string }>;
  server_defaults: {
    account_prompts: Record<string, string>;
    model_prompts: Record<string, string>;
  };
  resolved: Record<
    string,
    { adapter_key: string; label: string; builtin_prompt: string; server_override: string }
  >;
  preview?: string;
}

export interface SavedRudexPreset {
  id: string;
  name: string;
  created: number;
  data: Record<string, unknown>;
}
