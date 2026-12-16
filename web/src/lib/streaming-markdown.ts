/** Close dangling markdown fences / inline spans during streaming without touching fenced code. */
export function closeOpenMarkdown(raw: string): string {
  if (!raw) return "";
  let out = raw;
  const fenceLines = out.match(/^[ \t]*```/gm);
  if (fenceLines && fenceLines.length % 2 === 1) {
    return out + "\n```";
  }
  const lastNl = out.lastIndexOf("\n");
  const tail = out.slice(lastNl + 1);
  const withoutInline = tail.replace(/`[^`]*`/g, "");
  if (withoutInline.includes("`")) {
    return out + "`";
  }
  const boldCount = (withoutInline.match(/\*\*/g) || []).length;
  if (boldCount % 2 === 1) {
    out += "**";
  }
  return out;
}

const WORKSPACE_IMAGE_RE = /^[A-Za-z0-9_\u0400-\u04FF./ -]+\.(?:png|jpe?g|webp|gif|svg)$/i;

export function resolveChatImageSrc(src?: string, activeProjectId?: string): string | null {
  const raw = (src || "").trim();
  if (!raw) return null;
  if (/^(?:https?:|\/\/|javascript:|vbscript:|file:)/i.test(raw)) {
    return null;
  }
  if (raw.startsWith("data:image/") || raw.startsWith("blob:")) {
    return raw;
  }
  let s = raw;
  if (s.startsWith("api/media/") || s.startsWith("api/workspace/file?") || s.startsWith("api/projects/")) {
    s = `/agent/${s}`;
  }
  if (s.startsWith("/agent/api/media/")) {
    return s;
  }
  if (s.startsWith("/agent/api/workspace/file?") || /^\/agent\/api\/projects\/[^/?#]+\/file\?/.test(s)) {
    const qIdx = s.indexOf("?");
    const query = qIdx >= 0 ? s.slice(qIdx + 1) : "";
    let decoded = query;
    try {
      decoded = decodeURIComponent(query);
    } catch {
      return null;
    }
    if (decoded.includes("..")) {
      return null;
    }
    if (!/(?:^|&)(?:inline|download)=/.test(query)) {
      return `${s}&inline=1`;
    }
    return s;
  }
  let clean = s.replace(/^\.\//, "");
  if (clean.startsWith("/workspace/")) {
    clean = clean.slice("/workspace/".length);
  }
  clean = clean.replace(/^\/+/, "");
  if (!clean || clean.includes("..") || !WORKSPACE_IMAGE_RE.test(clean)) {
    return null;
  }
  const enc = encodeURIComponent(clean);
  return activeProjectId
    ? `/agent/api/projects/${encodeURIComponent(activeProjectId)}/file?path=${enc}&inline=1`
    : `/agent/api/workspace/file?path=${enc}&inline=1`;
}

export function isAllowedImageSrc(src?: string, activeProjectId?: string): boolean {
  return resolveChatImageSrc(src, activeProjectId) !== null;
}
