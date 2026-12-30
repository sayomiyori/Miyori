import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";

export async function GET() {
  const name = process.env.MIYORI_BRAND_NAME?.trim() || "Miyori Studio";
  const shortName = process.env.MIYORI_AGENT_NAME?.trim() || "Miyori";
  const desc =
    process.env.MIYORI_HERO_SUBTITLE_EN?.trim() ||
    "Self-hosted AI agent workspace with 512K context, projects, memory, and ComfyUI media studio.";
  return NextResponse.json(
    {
      name,
      short_name: shortName,
      description: desc,
      start_url: "/",
      display: "standalone",
      background_color: "#FAF9F7",
      theme_color: "#B24C4A",
      icons: [
        {
          src: "/icon-192.png",
          sizes: "192x192",
          type: "image/png",
          purpose: "any maskable",
        },
        {
          src: "/icon-512.png",
          sizes: "512x512",
          type: "image/png",
          purpose: "any maskable",
        },
        {
          src: "/icon.svg",
          sizes: "any",
          type: "image/svg+xml",
        },
      ],
    },
    {
      headers: {
        "Content-Type": "application/manifest+json; charset=utf-8",
        "Cache-Control": "no-store",
      },
    },
  );
}
