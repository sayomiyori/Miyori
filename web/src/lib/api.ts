import type {
  GpuInfo,
  MediaItem,
  MemoryItem,
  ModelCard,
  ProjectItem,
  SessionSummary,
} from "./types";

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  return {
    "X-Miyori-Request": "1",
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
      // ignore non-json error body
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export const api = {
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
  getMessages: (sid: string) =>
    reqJson<{ messages: { role: string; content: string; extra: Record<string, unknown>; created: number }[] }>(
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

  getProjects: () => reqJson<{ projects: ProjectItem[] }>("/agent/api/projects"),
  createProject: (body: { name: string; description: string; instructions: string; tone: string }) =>
    reqJson<{ project: ProjectItem }>("/agent/api/projects", { method: "POST", body: JSON.stringify(body) }),
  updateProject: (pid: string, body: Partial<ProjectItem>) =>
    reqJson<{ project: ProjectItem }>(`/agent/api/projects/${encodeURIComponent(pid)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteProject: (pid: string) =>
    reqJson<{ ok: boolean }>(`/agent/api/projects/${encodeURIComponent(pid)}`, { method: "DELETE" }),

  getMemories: (scope?: string) =>
    reqJson<{ memories: MemoryItem[] }>(
      scope ? `/agent/api/memories?scope=${encodeURIComponent(scope)}` : "/agent/api/memories",
    ),
  addMemory: (body: { content: string; scope: string }) =>
    reqJson<{ memory: MemoryItem }>("/agent/api/memories", { method: "POST", body: JSON.stringify(body) }),
  updateMemory: (mid: string, body: Partial<MemoryItem>) =>
    reqJson<{ memory: MemoryItem }>(`/agent/api/memories/${encodeURIComponent(mid)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteMemory: (mid: string) =>
    reqJson<{ ok: boolean }>(`/agent/api/memories/${encodeURIComponent(mid)}`, { method: "DELETE" }),

  getModels: () =>
    reqJson<{ models: ModelCard[]; roles: Record<string, string>; gpu: GpuInfo[]; platform_context: number }>(
      "/agent/api/models",
    ),
  switchModel: (model: string) =>
    reqJson<{ ok: boolean; port?: number; gpus?: number[] }>("/agent/api/models/switch", {
      method: "POST",
      body: JSON.stringify({ role: "agent", model, start: true }),
    }),

  getMedia: () => reqJson<{ items: MediaItem[] }>("/agent/api/media"),
  generateMedia: (body: {
    mode: "image" | "edit" | "video";
    prompt: string;
    negative_prompt?: string;
    width?: number;
    height?: number;
    steps?: number;
    seed?: number;
    source_image?: string;
  }) =>
    reqJson<{ ok: boolean; content?: string; error?: string }>("/agent/api/media/generate", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};

export function humanToolName(raw: string): string {
  if (!raw) return "Tool";
  if (raw.startsWith("mcp__browser-fast__")) return "Obscura: " + raw.slice(19);
  if (raw.startsWith("mcp__docs__")) return "Docs: " + raw.slice(11);
  if (raw.startsWith("mcp__comfy__")) return "ComfyUI: " + raw.slice(12);
  if (raw.startsWith("mcp__onec__")) return "1C: " + raw.slice(11);
  if (raw.startsWith("mcp__")) {
    const parts = raw.slice(5).split("__");
    return parts.length >= 2 ? `${parts[0]}: ${parts.slice(1).join("__")}` : raw;
  }
  const map: Record<string, string> = {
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
  };
  return map[raw] || raw;
}
