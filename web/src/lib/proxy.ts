export const dynamic = "force-dynamic";

const PASSTHROUGH_HEADERS = [
  "authorization",
  "x-miyori-request",
  "x-miyori-session-id",
  "traceparent",
  "content-type",
  "accept",
  "cookie",
  "range",
  "if-range",
  "if-none-match",
  "if-modified-since",
];

function checkOriginMatchesHost(req: Request): boolean {
  const origin = req.headers.get("origin");
  if (!origin) return true;
  const allow = (process.env.MIYORI_ALLOWED_ORIGINS || "")
    .split(",")
    .map((s) => s.trim().replace(/\/$/, ""))
    .filter(Boolean);
  if (allow.includes(origin.replace(/\/$/, ""))) return true;
  const host = (req.headers.get("x-forwarded-host") || req.headers.get("host") || "")
    .split(",")[0]
    .trim()
    .toLowerCase();
  if (!host) return false;
  try {
    return new URL(origin).host.toLowerCase() === host;
  } catch {
    return false;
  }
}

export async function proxyToUpstream(
  req: Request,
  envKey: "MIYORI_AGENT_ORIGIN" | "MIYORI_HUB_ORIGIN",
  fallback: string,
  pathParts: string[],
): Promise<Response> {
  if (!checkOriginMatchesHost(req)) {
    return Response.json({ detail: "origin not allowed" }, { status: 403 });
  }

  const base = (process.env[envKey] || fallback).replace(/\/$/, "");
  const incomingUrl = new URL(req.url);
  const subPath = pathParts.length > 0 ? "/" + pathParts.map(encodeURIComponent).join("/") : "/";
  const target = `${base}${subPath}${incomingUrl.search}`;

  const headers = new Headers();
  for (const name of PASSTHROUGH_HEADERS) {
    const val = req.headers.get(name);
    if (val) headers.set(name, val);
  }
  if (process.env.MIYORI_TRUST_PROXY === "1") {
    const xff = req.headers.get("x-forwarded-for");
    if (xff) headers.set("x-forwarded-for", xff);
  }
  const rawProto = (req.headers.get("x-forwarded-proto") || "").split(",")[0].trim().toLowerCase();
  if (incomingUrl.protocol === "https:") {
    headers.set("x-forwarded-proto", "https");
  } else if (rawProto === "https" || rawProto === "http") {
    headers.set("x-forwarded-proto", rawProto);
  }
  if (req.headers.get("origin")) {
    headers.set("origin", new URL(base).origin);
  }

  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  const init: RequestInit & { duplex?: "half" } = {
    method: req.method,
    headers,
    redirect: "manual",
    signal: req.signal,
  };
  if (hasBody && req.body) {
    init.body = req.body;
    init.duplex = "half";
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch (err) {
    const msg = err instanceof Error ? err.message : "upstream unreachable";
    return Response.json({ detail: `proxy error: ${msg}` }, { status: 502 });
  }

  const outHeaders = new Headers();
  for (const name of [
    "content-type",
    "content-length",
    "accept-ranges",
    "content-range",
    "etag",
    "last-modified",
    "traceparent",
    "www-authenticate",
    "cache-control",
    "content-disposition",
    "content-security-policy",
    "x-content-type-options",
    "x-frame-options",
    "referrer-policy",
    "x-accel-buffering",
    "retry-after",
  ]) {
    const val = upstream.headers.get(name);
    if (val) outHeaders.set(name, val);
  }
  const cookies = upstream.headers.getSetCookie ? upstream.headers.getSetCookie() : [];
  if (cookies.length > 0) {
    for (const c of cookies) outHeaders.append("set-cookie", c);
  } else {
    const singleCookie = upstream.headers.get("set-cookie");
    if (singleCookie) outHeaders.append("set-cookie", singleCookie);
  }
  if (!outHeaders.has("cache-control")) {
    outHeaders.set("cache-control", "no-store");
  }

  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: outHeaders,
  });
}
