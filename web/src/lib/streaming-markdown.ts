/** Close dangling markdown fences / bold / inline code spans during streaming (adapted from LocallyUncensored). */
export function closeOpenMarkdown(raw: string): string {
  if (!raw) return "";
  let out = raw;
  const fenceMatches = out.match(/```/g);
  if (fenceMatches && fenceMatches.length % 2 === 1) {
    out += "\n```";
  }
  const tail = out.slice(out.lastIndexOf("\n") + 1);
  const inlineCodeCount = (tail.replace(/```/g, "").match(/`/g) || []).length;
  if (inlineCodeCount % 2 === 1) {
    out += "`";
  }
  const boldCount = (tail.match(/\*\*/g) || []).length;
  if (boldCount % 2 === 1) {
    out += "**";
  }
  return out;
}

export function isAllowedImageSrc(src?: string): boolean {
  if (!src) return false;
  return (
    src.startsWith("/agent/api/media/") ||
    src.startsWith("api/media/") ||
    src.startsWith("data:image/") ||
    src.startsWith("blob:")
  );
}
