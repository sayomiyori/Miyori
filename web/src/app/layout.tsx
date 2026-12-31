import type { Metadata, Viewport } from "next";
import { IBM_Plex_Sans, Inter, JetBrains_Mono } from "next/font/google";
import { ThemeProvider } from "next-themes";
import { Toaster } from "sonner";
import { BrandProvider, type BrandConfig } from "@/components/BrandProvider";
import "./globals.css";

export const dynamic = "force-dynamic";

function readServerBrand(): BrandConfig {
  const brandName = process.env.MIYORI_BRAND_NAME?.trim() || "Miyori Studio";
  const agentNameRu = process.env.MIYORI_AGENT_NAME?.trim() || "Miyori";
  const agentNameEn = process.env.MIYORI_AGENT_NAME_EN?.trim() || agentNameRu;
  const agentNameDativeRu = process.env.MIYORI_AGENT_NAME_DATIVE?.trim() || agentNameRu;
  const agentGenderRu = process.env.MIYORI_AGENT_GENDER?.trim().toLowerCase() === "m" ? "m" : "f";
  return {
    brandName,
    agentNameRu,
    agentNameEn,
    agentNameDativeRu,
    agentGenderRu,
    logoBadge: (process.env.MIYORI_BRAND_BADGE?.trim() || "").slice(0, 4),
    heroSubtitleRu: process.env.MIYORI_HERO_SUBTITLE_RU?.trim() || "",
    heroSubtitleEn: process.env.MIYORI_HERO_SUBTITLE_EN?.trim() || "",
  };
}

const ibmPlex = IBM_Plex_Sans({
  subsets: ["latin", "cyrillic"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-ibm",
});

const inter = Inter({
  subsets: ["latin", "cyrillic"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-inter",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin", "cyrillic"],
  weight: ["400", "500", "600"],
  variable: "--font-mono",
});

export async function generateMetadata(): Promise<Metadata> {
  const b = readServerBrand();
  return {
    title: `${b.brandName} — Self-Hosted Agent Workspace`,
    description:
      b.heroSubtitleEn ||
      "Mobile-first PWA for Qwen 4 35B-A3B, 512K strict context with explicit auto-compaction, Vision, 1C/Obscura MCP, and GPU 2 Media Studio.",
    manifest: "/api/manifest",
    icons: {
      icon: [
        { url: "/icon.svg", type: "image/svg+xml" },
        { url: "/icon-192.png", sizes: "192x192", type: "image/png" },
      ],
      apple: "/icon-192.png",
    },
    appleWebApp: {
      capable: true,
      statusBarStyle: "default",
      title: b.brandName,
    },
  };
}

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  interactiveWidget: "resizes-content",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#faf9f7" },
    { media: "(prefers-color-scheme: dark)", color: "#121011" },
  ],
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const initialBrand = readServerBrand();
  return (
    <html
      lang="ru"
      suppressHydrationWarning
      className={`${ibmPlex.variable} ${inter.variable} ${jetbrainsMono.variable}`}
    >
      <body>
        <ThemeProvider attribute="class" defaultTheme="system" enableSystem={true}>
          <BrandProvider initialBrand={initialBrand}>
            {children}
          </BrandProvider>
          <Toaster richColors position="top-center" />
        </ThemeProvider>
      </body>
    </html>
  );
}
