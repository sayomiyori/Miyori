import { proxyToUpstream } from "@/lib/proxy";

export const dynamic = "force-dynamic";

async function handle(req: Request) {
  return proxyToUpstream(req, "MIYORI_AGENT_ORIGIN", "http://127.0.0.1:9444", []);
}

export { handle as GET, handle as POST, handle as PATCH, handle as PUT, handle as DELETE, handle as HEAD };
