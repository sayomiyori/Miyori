export const dynamic = "force-dynamic";

const PROXY_HEADERS_TIMEOUT_MS = 600_000;
const UNDICI_GLOBAL_DISPATCHER_SYM = Symbol.for("undici.globalDispatcher.1");
let proxyDispatcherPromise: Promise<unknown> | null = null;

const PROXY_ERROR_HEADERS: Record<string, string> = {
  "X-Frame-Options": "SAMEORIGIN",
  "Content-Security-Policy": "frame-ancestors 'self'",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "same-origin",
  "Cache-Control": "no-store",
};

function proxyErrorJson(detail: string, status: number): Response {
  return Response.json({ detail }, { status, headers: PROXY_ERROR_HEADERS });
}

function getProxyDispatcher(): Promise<unknown> {
  if (proxyDispatcherPromise) return proxyDispatcherPromise;
  proxyDispatcherPromise = (async () => {
    const g = globalThis as Record<symbol, unknown>;
    if (!g[UNDICI_GLOBAL_DISPATCHER_SYM]) {
      try {
        await fetch("data:text/plain,");
      } catch {
        // ignore bootstrap error
      }
    }
    const baseDispatcher = g[UNDICI_GLOBAL_DISPATCHER_SYM] as
      | { constructor?: new (opts: Record<string, unknown>) => unknown }
      | undefined;
    const AgentCtor = baseDispatcher?.constructor;
    if (typeof AgentCtor === "function") {
      try {
        return new AgentCtor({
          headersTimeout: PROXY_HEADERS_TIMEOUT_MS,
          bodyTimeout: 0,
        });
      } catch {
        return null;
      }
    }
    return null;
  })();
  return proxyDispatcherPromise;
}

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

function isTrustProxy(): boolean {
  return ["1", "true", "yes", "on"].includes(
    (process.env.MIYORI_TRUST_PROXY || "").trim().toLowerCase(),
  );
}

function rightmostCsvValue(raw: string | null): string {
  return (
    (raw || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
      .pop() || ""
  );
}

function checkOriginMatchesHost(req: Request, trustProxy: boolean): boolean {
  const origin = req.headers.get("origin");
  if (!origin) return true;
  const allow = (process.env.MIYORI_ALLOWED_ORIGINS || "")
    .split(",")
    .map((s) => s.trim().replace(/\/$/, ""))
    .filter(Boolean);
  if (allow.includes(origin.replace(/\/$/, ""))) return true;
  const rawHost = trustProxy
    ? rightmostCsvValue(req.headers.get("x-forwarded-host")) ||
      rightmostCsvValue(req.headers.get("host"))
    : rightmostCsvValue(req.headers.get("host"));
  const host = rawHost.toLowerCase();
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
  const trustProxy = isTrustProxy();
  if (!checkOriginMatchesHost(req, trustProxy)) {
    return proxyErrorJson("origin not allowed", 403);
  }

  const incomingUrl = new URL(req.url);
  const rawSegments = incomingUrl.pathname.split("/").filter(Boolean);
  for (const rawSeg of rawSegments) {
    let singleDecoded = rawSeg;
    try {
      singleDecoded = decodeURIComponent(rawSeg);
    } catch {
      return proxyErrorJson("invalid path segment", 400);
    }
    if (
      rawSeg === "." ||
      rawSeg === ".." ||
      singleDecoded === "." ||
      singleDecoded === ".." ||
      singleDecoded.includes("/") ||
      singleDecoded.includes("\\") ||
      singleDecoded.includes("\0")
    ) {
      return proxyErrorJson("invalid path segment", 400);
    }
  }
  for (const seg of pathParts) {
    if (
      seg === "." ||
      seg === ".." ||
      seg.includes("/") ||
      seg.includes("\\") ||
      seg.includes("\0")
    ) {
      return proxyErrorJson("invalid path segment", 400);
    }
  }

  const base = (process.env[envKey] || fallback).replace(/\/$/, "");
  const subPath = pathParts.length > 0 ? "/" + pathParts.map(encodeURIComponent).join("/") : "/";
  const target = `${base}${subPath}${incomingUrl.search}`;

  const headers = new Headers();
  for (const name of PASSTHROUGH_HEADERS) {
    const val = req.headers.get(name);
    if (val) headers.set(name, val);
  }
  if (trustProxy) {
    const xff = req.headers.get("x-forwarded-for");
    if (xff) headers.set("x-forwarded-for", xff);
  }
  let forwardedProto = incomingUrl.protocol === "https:" ? "https" : "http";
  if (trustProxy) {
    const rawProto = rightmostCsvValue(req.headers.get("x-forwarded-proto")).toLowerCase();
    if (rawProto === "https" || rawProto === "http") {
      forwardedProto = rawProto;
    }
  }
  headers.set("x-forwarded-proto", forwardedProto);
  if (req.headers.get("origin")) {
    headers.set("origin", new URL(base).origin);
  }

  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  const dispatcher = await getProxyDispatcher();
  const init: RequestInit & { duplex?: "half"; dispatcher?: unknown } = {
    method: req.method,
    headers,
    redirect: "manual",
    signal: req.signal,
  };
  if (dispatcher) {
    init.dispatcher = dispatcher;
  }
  if (hasBody && req.body) {
    init.body = req.body;
    init.duplex = "half";
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch (err) {
    const msg = err instanceof Error ? err.message : "upstream unreachable";
    return proxyErrorJson(`proxy error: ${msg}`, 502);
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
    "permissions-policy",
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
