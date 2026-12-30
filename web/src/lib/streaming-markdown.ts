/**
 * Split streaming markdown into stable completed top-level blocks and one active tail block
 * so ReactMarkdown only re-parses the growing tail instead of O(N^2) full-document re-parsing.
 */
const REF_LINK_DEF_RE = /^[ \t]{0,3}\[[^\]]+\]:[ \t]/m;
const FENCE_OPEN_RE = /^[ \t]{0,3}(`{3,}|~{3,})/;
const INDENTED_CONT_RE = /^[ \t]{2,}\S/;
const ORDERED_LIST_RE = /^[ \t]{0,3}\d+[.)][ \t]/;
const TABLE_ROW_RE = /^[ \t]*\|/;

export function splitStreamingMarkdownBlocks(raw: string): { completed: string[]; active: string } {
  if (!raw) return { completed: [], active: "" };
  if (REF_LINK_DEF_RE.test(raw)) {
    return { completed: [], active: raw };
  }
  const lines = raw.split("\n");
  const completed: string[] = [];
  let buf: string[] = [];
  let inFence = false;
  let fenceChar = "";
  let fenceLen = 0;

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!inFence) {
      const m = line.match(FENCE_OPEN_RE);
      if (m) {
        inFence = true;
        fenceChar = m[1][0];
        fenceLen = m[1].length;
        buf.push(line);
        i += 1;
        continue;
      }
      if (line.trim() === "" && buf.length > 0) {
        let j = i;
        while (j < lines.length && lines[j].trim() === "") j += 1;
        if (j < lines.length) {
          const nextLine = lines[j];
          const prevNonEmpty = buf[buf.length - 1] || "";
          const keepJoined =
            INDENTED_CONT_RE.test(nextLine) ||
            ORDERED_LIST_RE.test(nextLine) ||
            (TABLE_ROW_RE.test(prevNonEmpty) && TABLE_ROW_RE.test(nextLine));
          if (!keepJoined) {
            completed.push(buf.join("\n"));
            buf = [];
            i = j;
            continue;
          }
        }
      }
      buf.push(line);
      i += 1;
    } else {
      buf.push(line);
      const trimmed = line.trim();
      const closeRe = new RegExp(`^[ \\t]{0,3}${fenceChar === "`" ? "`" : "~"}{${fenceLen},}[ \\t]*$`);
      if (trimmed.length >= fenceLen && closeRe.test(line)) {
        inFence = false;
        fenceChar = "";
        fenceLen = 0;
      }
      i += 1;
    }
  }
  return { completed, active: buf.join("\n") };
}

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
