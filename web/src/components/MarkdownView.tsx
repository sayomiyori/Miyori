"use client";

import React, { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Copy, ImageOff } from "lucide-react";
import { closeOpenMarkdown, isAllowedImageSrc } from "@/lib/streaming-markdown";

function CodeBlock({ className, children }: { className?: string; children?: React.ReactNode }) {
  const [copied, setCopied] = useState(false);
  const text = String(children ?? "").replace(/\n$/, "");
  const isBlock = Boolean(className) || text.includes("\n");

  if (!isBlock) {
    return (
      <code className="rounded px-1.5 py-0.5 font-mono text-[0.88em] bg-[var(--surface-2)] text-[var(--text)] border border-[var(--border)]">
        {children}
      </code>
    );
  }

  return (
    <div className="my-2.5 overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface-2)]">
      <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-1.5 text-xs text-[var(--muted)]">
        <span className="font-mono">{className?.replace("language-", "") || "code"}</span>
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
          <span>{copied ? "Copied" : "Copy"}</span>
        </button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-[13px] leading-relaxed text-[var(--text)]">
        <code>{text}</code>
      </pre>
    </div>
  );
}

export function MarkdownView({ text, streaming = false }: { text: string; streaming?: boolean }) {
  const prepared = streaming ? closeOpenMarkdown(text) : text;
  return (
    <div className="prose-miyori space-y-2.5 leading-relaxed text-[var(--text)]">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          code: ({ className, children }) => <CodeBlock className={className}>{children}</CodeBlock>,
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
                className="text-[var(--accent)] underline decoration-[var(--accent-border)] underline-offset-2 hover:text-[var(--accent-hover)]"
              >
                {children}
              </a>
            );
          },
          img: ({ src, alt }) => {
            const s = typeof src === "string" ? src : "";
            if (!isAllowedImageSrc(s)) {
              return (
                <span className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-xs text-[var(--muted)]">
                  <ImageOff className="h-3.5 w-3.5" />
                  blocked external image ({alt || "url"})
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
          ul: ({ children }) => <ul className="list-disc pl-5 space-y-1">{children}</ul>,
          ol: ({ children }) => <ol className="list-decimal pl-5 space-y-1">{children}</ol>,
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
