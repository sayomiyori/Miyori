/**
 * Split streaming markdown into stable completed top-level blocks and one active tail block
 * so ReactMarkdown only re-parses the growing tail instead of O(N^2) full-document re-parsing.
 */
const REF_LINK_DEF_RE = /^[ ]{0,3}\[[^\]]+\]:(?:[ \t\r]|$)/m;
const FENCE_OPEN_RE = /^[ ]{0,3}(`{3,}|~{3,})(.*)$/;
const INDENTED_CONT_RE = /^[ \t]{2,}\S/;
const ORDERED_LIST_RE = /^[ \t]{0,3}\d+[.)][ \t]/;
const TABLE_ROW_RE = /^[ \t]*\|/;

interface OpenFence {
  char: "`" | "~";
  len: number;
}

function matchOpeningFence(line: string): OpenFence | null {
  const m = line.match(FENCE_OPEN_RE);
  if (!m) return null;
  const marker = m[1];
  const rest = m[2];
  const char = marker[0] as "`" | "~";
  // CommonMark 4.5: backtick fence info string cannot contain backticks
  if (char === "`" && rest.includes("`")) {
    return null;
  }
  return { char, len: marker.length };
}

function isClosingFence(line: string, fenceChar: "`" | "~", fenceLen: number): boolean {
  let idx = 0;
  const n = line.length;
  while (idx < n && idx < 3 && line[idx] === " ") idx += 1;
  let count = 0;
  while (idx < n && line[idx] === fenceChar) {
    count += 1;
    idx += 1;
  }
  if (count < fenceLen) return false;
  while (idx < n) {
    const ch = line[idx];
    if (ch !== " " && ch !== "\t" && ch !== "\r") return false;
    idx += 1;
  }
  return true;
}

function findOpenFence(raw: string): OpenFence | null {
  let open: OpenFence | null = null;
  const lines = raw.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!open) {
      open = matchOpeningFence(line);
    } else if (isClosingFence(line, open.char, open.len)) {
      open = null;
    }
  }
  return open;
}

export function splitStreamingMarkdownBlocks(raw: string): { completed: string[]; active: string } {
  if (!raw) return { completed: [], active: "" };
  if (REF_LINK_DEF_RE.test(raw)) {
    return { completed: [], active: raw };
  }
  const lines = raw.split("\n");
  const completed: string[] = [];
  let buf: string[] = [];
  let openFence: OpenFence | null = null;

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!openFence) {
      const opened = matchOpeningFence(line);
      if (opened) {
        openFence = opened;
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
      if (isClosingFence(line, openFence.char, openFence.len)) {
        openFence = null;
      }
      i += 1;
    }
  }
  return { completed, active: buf.join("\n") };
}

/** Close dangling markdown fences / inline spans during streaming without touching fenced code. */
export function closeOpenMarkdown(raw: string): string {
  if (!raw) return "";
  const openFence = findOpenFence(raw);
  if (openFence) {
    return raw + "\n" + openFence.char.repeat(openFence.len);
  }
  let out = raw;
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
  const mediaMatch = clean.match(/^(?:users\/[^/]+\/)?media\/([^/]+)$/);
  if (mediaMatch) {
    return `/agent/api/media/file/${encodeURIComponent(mediaMatch[1])}`;
  }
  const enc = encodeURIComponent(clean);
  return activeProjectId
    ? `/agent/api/projects/${encodeURIComponent(activeProjectId)}/file?path=${enc}&inline=1`
    : `/agent/api/workspace/file?path=${enc}&inline=1`;
}

export function isAllowedImageSrc(src?: string, activeProjectId?: string): boolean {
  return resolveChatImageSrc(src, activeProjectId) !== null;
}
