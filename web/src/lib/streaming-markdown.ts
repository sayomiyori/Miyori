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

export function isAllowedImageSrc(src?: string): boolean {
  if (!src) return false;
  return (
    src.startsWith("/agent/api/media/") ||
    src.startsWith("api/media/") ||
    src.startsWith("data:image/") ||
    src.startsWith("blob:")
  );
}
