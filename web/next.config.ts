import type { NextConfig } from "next";

const AGENT_ORIGIN = (process.env.MIYORI_AGENT_ORIGIN || "http://127.0.0.1:9444").replace(/\/$/, "");
const HUB_ORIGIN = (process.env.MIYORI_HUB_ORIGIN || "http://127.0.0.1:9443").replace(/\/$/, "");

const nextConfig: NextConfig = {
  images: { unoptimized: true },
  async rewrites() {
    return [
      { source: "/agent/:path*", destination: `${AGENT_ORIGIN}/:path*` },
      { source: "/hub/:path*", destination: `${HUB_ORIGIN}/:path*` },
    ];
  },
};

export default nextConfig;
