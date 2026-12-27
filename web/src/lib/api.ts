import type { OfficePreviewPayload } from "@/components/OfficePreview";
import type {
  AccountEntry,
  AuthUser,
  ChatAttachment,
  CtxVaultStats,
  FsBrowseResult,
  GpuInfo,
  MediaItem,
  MemoryItem,
  McpCatalogEntry,
  ModelCard,
  PendingApproval,
  PluginEntry,
  ProjectItem,
  PromptCatalogResponse,
  ProviderItem,
  ProvidersState,
  SessionSummary,
  SkillEntry,
  TelemetrySnapshot,
  McpCallLogEntry,
  McpServerSnapshot,
  ToolsCatalogResponse,
  WorkspaceFilesResult,
} from "./types";

function hexTrace(bytesLen: number): string {
  const bytes = new Uint8Array(bytesLen);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytesLen; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function createTraceparent(): string {
  return `00-${hexTrace(16)}-${hexTrace(8)}-01`;
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  return {
    "X-Miyori-Request": "1",
    traceparent: createTraceparent(),
    ...extra,
  };
}

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: "include",
    ...init,
    headers: authHeaders({
      "Content-Type": "application/json",
      ...(init?.headers as Record<string, string> | undefined),
    }),
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      msg = body.detail || body.error || msg;
    } catch {
      // ignore non-json body
    }
    const err = new Error(msg) as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  return (await res.json()) as T;
}

export const api = {
  eisStatus: (model: string, signal: AbortSignal) =>
    reqJson<{ model: boolean | null; photos: boolean | null }>(
      `/agent/api/eis/status?model=${encodeURIComponent(model)}`, { cache: "no-store", signal },
    ),
  // Auth & accounts
  getMe: () => reqJson<{ user: AuthUser }>("/agent/api/auth/me"),
  login: (username: string, password: string) =>
    reqJson<{ ok: boolean; user: AuthUser }>("/agent/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  logout: () => reqJson<{ ok: boolean }>("/agent/api/auth/logout", { method: "POST" }),
  saveUserPrefs: (prefs: Record<string, unknown>) =>
    reqJson<{ ok: boolean; prefs: Record<string, unknown> }>("/agent/api/auth/prefs", {
      method: "PUT",
      body: JSON.stringify({ prefs }),
    }),
  changePassword: (current_password: string, new_password: string) =>
    reqJson<{ ok: boolean }>("/agent/api/auth/password", {
      method: "POST",
      body: JSON.stringify({ current_password, new_password }),
    }),
  getUsers: () => reqJson<{ users: AccountEntry[] }>("/agent/api/users"),
  createUser: (body: { username: string; password: string; display_name?: string; role?: string }) =>
    reqJson<{ user: AccountEntry }>("/agent/api/users", { method: "POST", body: JSON.stringify(body) }),
  deleteUser: (username: string) =>
    reqJson<{ ok: boolean }>(`/agent/api/users/${encodeURIComponent(username)}`, { method: "DELETE" }),

  // Sessions
  getSessions: (projectId?: string) =>
    reqJson<{ sessions: SessionSummary[] }>(
      projectId !== undefined ? `/agent/api/sessions?project_id=${encodeURIComponent(projectId)}` : "/agent/api/sessions",
    ),
  createSession: (model = "", projectId = "", tone = "balanced") =>
    reqJson<{ id: string }>(
      `/agent/api/sessions?model=${encodeURIComponent(model)}&project_id=${encodeURIComponent(projectId)}&tone=${encodeURIComponent(tone)}`,
      { method: "POST" },
    ),
  patchSession: (sid: string, body: { title?: string; project_id?: string; tone?: string }) =>
    reqJson<{ session: SessionSummary }>(`/agent/api/sessions/${encodeURIComponent(sid)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteSession: (sid: string) =>
    reqJson<{ ok: boolean }>(`/agent/api/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" }),
  cancelTurn: (turnId: string) =>
    reqJson<{ ok: boolean; turn_id: string; status: string }>(
      `/agent/api/turns/${encodeURIComponent(turnId)}/cancel`,
      { method: "POST" },
    ),
  listApprovals: (sessionId?: string) =>
    reqJson<{ approvals: PendingApproval[] }>(
      sessionId ? `/agent/api/approvals?session_id=${encodeURIComponent(sessionId)}` : "/agent/api/approvals",
    ),
  resolveApproval: (approvalId: string, decision: "approve" | "deny", reason = "") =>
    reqJson<{ ok: boolean; id: string; decision: string }>(
      `/agent/api/approvals/${encodeURIComponent(approvalId)}`,
      {
        method: "POST",
        body: JSON.stringify({ decision, reason }),
      },
    ),
  getMessages: (sid: string) =>
    reqJson<{
      messages: { role: string; content: string; extra: Record<string, unknown>; created: number }[];
      active_turn?: { id: string; status: string; steps?: number; started?: number; trace_id?: string; stage?: string } | null;
    }>(
      `/agent/api/sessions/${encodeURIComponent(sid)}/messages`,
    ),
  compactSession: (sid: string, model?: string) =>
    reqJson<{
      ok: boolean;
      compacted: boolean;
      mode?: string;
      tier?: string;
      before: number;
      after: number;
      before_tokens?: number;
      after_tokens?: number;
      saved_memories?: { id: string; scope: string; content: string }[];
      summary?: string;
    }>(
      `/agent/api/sessions/${encodeURIComponent(sid)}/compact${model ? `?model=${encodeURIComponent(model)}` : ""}`,
      { method: "POST" },
    ),

  // Projects & Server Filesystems
  browseDirs: (kind: "local" | "remote", path = "", sshHost = "") =>
    reqJson<FsBrowseResult>(
      `/agent/api/fs/dirs?kind=${encodeURIComponent(kind)}&path=${encodeURIComponent(path)}&ssh_host=${encodeURIComponent(sshHost)}`,
    ),
  makeDir: (body: { path: string; kind: "local" | "remote"; ssh_host?: string }) =>
    reqJson<{ ok: boolean; path: string }>("/agent/api/fs/mkdir", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getProjects: () => reqJson<{ projects: ProjectItem[] }>("/agent/api/projects"),
  createProject: (body: {
    name: string;
    description: string;
    instructions: string;
    tone: string;
    kind?: "local" | "remote";
    workspace_path?: string;
    ssh_host?: string;
    create_dir?: boolean;
    skip_workspace?: boolean;
  }) => reqJson<{ project: ProjectItem }>("/agent/api/projects", { method: "POST", body: JSON.stringify(body) }),
  updateProject: (pid: string, body: Partial<ProjectItem>) =>
    reqJson<{ project: ProjectItem }>(`/agent/api/projects/${encodeURIComponent(pid)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteProject: (pid: string) =>
    reqJson<{ ok: boolean }>(`/agent/api/projects/${encodeURIComponent(pid)}`, { method: "DELETE" }),

  // Autonomous project workspace files & preview
  listProjectFiles: (pid?: string) =>
    reqJson<WorkspaceFilesResult>(
      pid ? `/agent/api/projects/${encodeURIComponent(pid)}/files` : "/agent/api/workspace/files",
    ),
  readProjectFile: (path: string, pid?: string) =>
    reqJson<{ ok: boolean; path: string; content: string; size: number }>(
      pid
        ? `/agent/api/projects/${encodeURIComponent(pid)}/file?path=${encodeURIComponent(path)}`
        : `/agent/api/workspace/file?path=${encodeURIComponent(path)}`,
    ),
  saveProjectFile: (path: string, content: string, pid?: string) =>
    reqJson<{ ok: boolean; path: string; bytes: number }>(
      pid ? `/agent/api/projects/${encodeURIComponent(pid)}/file` : "/agent/api/workspace/file",
      { method: "PUT", body: JSON.stringify({ path, content }) },
    ),
  uploadWorkspaceFile: async (file: File, pid?: string): Promise<ChatAttachment> => {
    const q = new URLSearchParams({ name: file.name || "file" });
    if (pid) q.set("project_id", pid);
    const res = await fetch(`/agent/api/workspace/upload?${q.toString()}`, {
      method: "POST",
      credentials: "include",
      headers: {
        "X-Miyori-Request": "1",
        "Content-Type": file.type || "application/octet-stream",
      },
      body: file,
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        if (j?.detail) detail = String(j.detail);
      } catch {
        // keep status text
      }
      throw new Error(detail);
    }
    return res.json() as Promise<ChatAttachment>;
  },
  getOfficePreview: (path: string, pid?: string) =>
    reqJson<OfficePreviewPayload>(
      pid
        ? `/agent/api/projects/${encodeURIComponent(pid)}/office-preview?path=${encodeURIComponent(path)}`
        : `/agent/api/workspace/office-preview?path=${encodeURIComponent(path)}`,
    ),

  // Memories
  getMemories: (scope?: string, category?: string) => {
    const q = new URLSearchParams();
    if (scope) q.set("scope", scope);
    if (category) q.set("category", category);
    const qs = q.toString();
    return reqJson<{ memories: MemoryItem[] }>(qs ? `/agent/api/memories?${qs}` : "/agent/api/memories");
  },
  addMemory: (body: { content: string; scope: string; category?: string }) =>
    reqJson<{ memory: MemoryItem }>("/agent/api/memories", { method: "POST", body: JSON.stringify(body) }),
  updateMemory: (mid: string, body: Partial<MemoryItem>) =>
    reqJson<{ memory: MemoryItem }>(`/agent/api/memories/${encodeURIComponent(mid)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteMemory: (mid: string) =>
    reqJson<{ ok: boolean }>(`/agent/api/memories/${encodeURIComponent(mid)}`, { method: "DELETE" }),

  // Models, Providers & Orchestrator
  getModels: () =>
    reqJson<{
      models: ModelCard[];
      roles: Record<string, string>;
      gpu: GpuInfo[];
      platform_context: number;
      orchestrator?: { model: string; enabled: boolean };
      review_model?: string;
    }>("/agent/api/models"),
  switchModel: (model: string) =>
    reqJson<{ ok: boolean; port?: number; gpus?: number[] }>("/agent/api/models/switch", {
      method: "POST",
      body: JSON.stringify({ role: "agent", model, start: true }),
    }),
  getProviders: () => reqJson<ProvidersState>("/agent/api/providers"),
  saveProvider: (body: {
    id?: string;
    kind: string;
    label: string;
    base: string;
    protocol?: string;
    api_key?: string;
    clear_key?: boolean;
    models?: string[] | string;
    enabled?: boolean;
    context_max?: number;
  }) => reqJson<{ provider: ProviderItem }>("/agent/api/providers", { method: "POST", body: JSON.stringify(body) }),
  deleteProvider: (pid: string) =>
    reqJson<{ ok: boolean }>(`/agent/api/providers/${encodeURIComponent(pid)}`, { method: "DELETE" }),
  testProvider: (pid: string) =>
    reqJson<{ ok: boolean; models: string[]; count?: number; error?: string }>(
      `/agent/api/providers/${encodeURIComponent(pid)}/test`,
      { method: "POST" },
    ),
  setOrchestrator: (model: string, enabled: boolean) =>
    reqJson<{ model: string; enabled: boolean }>("/agent/api/providers/orchestrator", {
      method: "POST",
      body: JSON.stringify({ model, enabled }),
    }),
  setReviewModel: (model: string) =>
    reqJson<{ model: string }>("/agent/api/providers/review", {
      method: "POST",
      body: JSON.stringify({ model }),
    }),

  // Media GPU 2
  getMedia: (resultsOnly = false) => reqJson<{ items: MediaItem[] }>(
    resultsOnly ? "/agent/api/media?results_only=true" : "/agent/api/media",
  ),
  generateMedia: (body: {
    mode: "image" | "video" | "upscale";
    prompt?: string;
    negative_prompt?: string;
    width?: number;
    height?: number;
    steps?: number;
    seed?: number;
    source_image?: string;
    model?: string;
    frames?: number;
    scale?: number;
    variants?: number;
    restore_blurry?: boolean;
  }) =>
    reqJson<{ ok: boolean; content?: string; error?: string }>("/agent/api/media/generate", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getStudioFlowStatus: () =>
    reqJson<import("./types").StudioFlowStatus>("/agent/api/media/studioflow/status"),
  runStudioFlow: (body: {
    source_images: string[];
    track: import("./types").StudioFlowTrack;
    target_size?: number;
    matting?: "birefnet" | "floodfill";
    auto_level?: boolean;
    light_mix?: number;
    occupancy?: number;
    add_contact_shadow?: boolean;
    creativity?: number;
  }) =>
    reqJson<import("./types").StudioFlowResponse>("/agent/api/media/studioflow", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // Telemetry, Tools, MCP Health, Skills & Data Controls
  getTelemetry: () => reqJson<TelemetrySnapshot>("/agent/api/telemetry"),
  getTools: () => reqJson<ToolsCatalogResponse>("/agent/api/tools"),
  getMcpStatus: (probe = false) =>
    reqJson<{ servers: McpServerSnapshot[]; summary?: Record<string, unknown> }>(
      `/agent/api/mcp/status${probe ? "?probe=1" : ""}`,
    ),
  resetMcpServer: (name: string) =>
    reqJson<{ ok: boolean; server: McpServerSnapshot }>(
      `/agent/api/mcp/${encodeURIComponent(name)}/reset`,
      { method: "POST" },
    ),
  getMcpLogs: (server = "", limit = 40) =>
    reqJson<{ logs: McpCallLogEntry[] }>(
      `/agent/api/mcp/logs?limit=${limit}${server ? `&server=${encodeURIComponent(server)}` : ""}`,
    ),
  getSkills: () => reqJson<{ skills: SkillEntry[] }>("/agent/api/skills"),
  saveSkill: (body: { name: string; description: string; body: string }) =>
    reqJson<{ skill: SkillEntry }>("/agent/api/skills", { method: "POST", body: JSON.stringify(body) }),
  deleteSkill: (name: string) =>
    reqJson<{ ok: boolean }>(`/agent/api/skills/${encodeURIComponent(name)}`, { method: "DELETE" }),
  getPlugins: () => reqJson<{ ok: boolean; plugins: PluginEntry[] }>("/agent/api/plugins"),
  togglePlugin: (pluginId: string, enabled: boolean) =>
    reqJson<{ ok: boolean; plugin_id: string; enabled: boolean }>(
      `/agent/api/plugins/${encodeURIComponent(pluginId)}/toggle`,
      { method: "POST", body: JSON.stringify({ enabled }) },
    ),
  getMcpCatalog: () => reqJson<{ ok: boolean; source: string; servers: McpCatalogEntry[] }>("/agent/api/mcp/catalog"),
  toggleMcpCatalog: (name: string, enabled: boolean) =>
    reqJson<{ ok: boolean; name: string; enabled: boolean; configured: string[] }>(
      `/agent/api/mcp/catalog/${encodeURIComponent(name)}/toggle`,
      { method: "POST", body: JSON.stringify({ enabled }) },
    ),
  getPromptsCatalog: () => reqJson<PromptCatalogResponse>("/agent/api/prompts"),
  savePromptDefaults: (body: {
    account_prompts?: Record<string, string>;
    model_prompts?: Record<string, string>;
  }) =>
    reqJson<{ ok: boolean; server_defaults: PromptCatalogResponse["server_defaults"] }>(
      "/agent/api/prompts/defaults",
      { method: "POST", body: JSON.stringify(body) },
    ),
  getCtxStats: () => reqJson<CtxVaultStats>("/agent/api/ctx-stats"),
  purgeCtxIndex: () => reqJson<{ ok: boolean; purged: number }>("/agent/api/ctx-index", { method: "DELETE" }),
  dropAllSessions: () => reqJson<{ ok: boolean; deleted: number }>("/agent/api/sessions?confirm=1", { method: "DELETE" }),
};
