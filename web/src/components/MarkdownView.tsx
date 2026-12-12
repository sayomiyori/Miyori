"use client";

import React, { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Code2, Copy, ExternalLink, ImageOff } from "lucide-react";
import { closeOpenMarkdown, isAllowedImageSrc } from "@/lib/streaming-markdown";
import type { ArtifactItem, UiLang } from "@/lib/types";
import { ChartBlock } from "./ChartBlock";
import { MermaidBlock } from "./MermaidBlock";

function CodeBlock({
  className,
  children,
  streaming = false,
  lang = "ru",
  onOpenArtifact,
}: {
  className?: string;
  children?: React.ReactNode;
  streaming?: boolean;
  lang?: UiLang;
  onOpenArtifact?: (art: ArtifactItem) => void;
}) {
  const [copied, setCopied] = useState(false);
  const text = String(children ?? "").replace(/\n$/, "");
  const isBlock = Boolean(className) || text.includes("\n");
  const codeLang = (className?.replace("language-", "") || "code").trim().toLowerCase();

  if (codeLang === "chart" || codeLang === "json:chart") {
    return <ChartBlock raw={text} streaming={streaming} lang={lang} onOpenArtifact={onOpenArtifact} />;
  }
  if (codeLang === "mermaid") {
    return <MermaidBlock code={text} streaming={streaming} lang={lang} onOpenArtifact={onOpenArtifact} />;
  }

  if (!isBlock) {
    return (
      <code className="rounded border border-[var(--border)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[0.88em] text-[var(--text)]">
        {children}
      </code>
    );
  }

  return (
    <div className="my-2.5 overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface-2)]">
      <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-1.5 text-xs text-[var(--muted)]">
        <span className="font-mono">{codeLang}</span>
        <div className="flex items-center gap-2">
          {onOpenArtifact && (
            <button
              type="button"
              onClick={() =>
                onOpenArtifact({
                  title: `snippet.${codeLang === "code" ? "txt" : codeLang}`,
                  language: codeLang,
                  content: text,
                })
              }
              className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 hover:text-[var(--accent)]"
            >
              <Code2 className="h-3.5 w-3.5" />
              <span>{lang === "en" ? "Canvas" : "В Холст"}</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              navigator.clipboard?.writeText(text);
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            }}
            className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 hover:text-[var(--text)]"
          >
            {copied ? <Check className="h-3.5 w-3.5 text-[var(--ok)]" /> : <Copy className="h-3.5 w-3.5" />}
            <span>{copied ? (lang === "en" ? "Copied" : "Готово") : lang === "en" ? "Copy" : "Копировать"}</span>
          </button>
        </div>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-[13px] leading-relaxed text-[var(--text)]">
        <code>{text}</code>
      </pre>
    </div>
  );
}

export function MarkdownView({
  text,
  streaming = false,
  lang = "ru",
  onOpenArtifact,
}: {
  text: string;
  streaming?: boolean;
  lang?: UiLang;
  onOpenArtifact?: (art: ArtifactItem) => void;
}) {
  const prepared = streaming ? closeOpenMarkdown(text) : text;
  return (
    <div className="miyori-chat-prose space-y-2.5 leading-relaxed text-[var(--text)]">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          code: ({ className, children }) => (
            <CodeBlock className={className} streaming={streaming} lang={lang} onOpenArtifact={onOpenArtifact}>
              {children}
            </CodeBlock>
          ),
          pre: ({ children }) => <>{children}</>,
          a: ({ href, children }) => {
            const clean = typeof href === "string" ? href.trim() : "";
            const safe = /^(https?:\/\/|mailto:|\/|#)/i.test(clean);
            if (!safe) {
              return <span className="underline decoration-dotted underline-offset-2">{children}</span>;
            }
            return (
              <a
                href={clean}
                target="_blank"
                rel="noreferrer noopener"
                className="inline-flex items-center gap-1 rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2.5 py-0.5 align-baseline text-xs font-medium text-[var(--accent)] no-underline transition-colors hover:border-[var(--accent)] hover:bg-[var(--accent)] hover:text-white"
              >
                <span>{children}</span>
                <ExternalLink className="h-3 w-3 shrink-0 opacity-80" />
              </a>
            );
          },
          img: ({ src, alt }) => {
            const s = typeof src === "string" ? src : "";
            if (!isAllowedImageSrc(s)) {
              return (
                <span className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-xs text-[var(--muted)]">
                  <ImageOff className="h-3.5 w-3.5" />
                  {lang === "en" ? "blocked external image" : "внешнее изображение скрыто"} ({alt || "url"})
                </span>
              );
            }
            const resolved = s.startsWith("api/media/") ? `/agent/${s}` : s;
            return (
              <img
                src={resolved}
                alt={alt || "attachment"}
                className="my-2 max-h-80 rounded-xl border border-[var(--border)] object-contain"
              />
            );
          },
          ul: ({ children }) => <ul className="list-disc space-y-1 pl-5">{children}</ul>,
          ol: ({ children }) => <ol className="list-decimal space-y-1 pl-5">{children}</ol>,
          table: ({ children }) => (
            <div className="overflow-x-auto rounded-lg border border-[var(--border)]">
              <table className="w-full border-collapse text-sm">{children}</table>
            </div>
          ),
          th: ({ children }) => (
            <th className="border-b border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-left font-medium">
              {children}
            </th>
          ),
          td: ({ children }) => <td className="border-b border-[var(--border)] px-3 py-1.5">{children}</td>,
        }}
      >
        {prepared}
      </ReactMarkdown>
    </div>
  );
}
