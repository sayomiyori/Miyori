"use client";

import React, { useMemo, useState } from "react";
import dynamic from "next/dynamic";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Code2, Copy, FileText, ImageOff } from "lucide-react";
import { copyText } from "@/lib/clipboard";
import { closeOpenMarkdown, resolveChatImageSrc, splitStreamingMarkdownBlocks } from "@/lib/streaming-markdown";
import { useSmoothStream } from "@/lib/smooth-stream";
import type { ArtifactItem, UiLang } from "@/lib/types";

const ChartBlock = dynamic(() => import("./ChartBlock").then((m) => m.ChartBlock), {
  ssr: false,
});
const MermaidBlock = dynamic(() => import("./MermaidBlock").then((m) => m.MermaidBlock), {
  ssr: false,
});

const REMARK_PLUGINS = [remarkGfm];

const CODE_EXT_MAP: Record<string, string> = {
  python: "py",
  typescript: "ts",
  javascript: "js",
  bash: "sh",
  shell: "sh",
  powershell: "ps1",
  markdown: "md",
  yml: "yaml",
  rust: "rs",
  csharp: "cs",
  kotlin: "kt",
  ruby: "rb",
  code: "txt",
  text: "txt",
};

const CodeBlock = React.memo(function CodeBlock({
  className,
  children,
  streaming = false,
  lang = "ru",
  onOpenArtifact,
  onOpenWorkspaceFile,
  workspaceFilePaths,
}: {
  className?: string;
  children?: React.ReactNode;
  streaming?: boolean;
  lang?: UiLang;
  onOpenArtifact?: (art: ArtifactItem) => void;
  onOpenWorkspaceFile?: (path: string) => void;
  workspaceFilePaths?: string[];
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
    const cleanInline = text.trim().replace(/^\.\//, "");
    const matchedPath =
      onOpenWorkspaceFile && workspaceFilePaths?.length
        ? workspaceFilePaths.find((p) => {
            const np = p.replace(/^\.\//, "");
            const base = np.split("/").pop() || np;
            return cleanInline === np || cleanInline === base;
          })
        : undefined;
    if (matchedPath && onOpenWorkspaceFile) {
      return (
        <button
          type="button"
          onClick={() => onOpenWorkspaceFile(matchedPath)}
          title={lang === "en" ? `Open ${matchedPath}` : `Открыть ${matchedPath}`}
          className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--accent-border)] bg-[var(--accent-soft)] px-1.5 py-[1px] font-mono text-[0.86em] text-[var(--accent)] transition-colors hover:bg-[var(--accent)] hover:text-[var(--on-accent)]"
        >
          <FileText className="h-3 w-3 shrink-0" />
          <span>{children}</span>
        </button>
      );
    }
    return (
      <code className="rounded-md border border-[var(--border)]/80 bg-[var(--surface-2)]/90 px-1.5 py-[1px] font-mono text-[0.86em] text-[var(--accent)]">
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
                  title: `snippet.${CODE_EXT_MAP[codeLang] || codeLang}`,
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
            onClick={async () => {
              const ok = await copyText(text);
              if (ok) {
                setCopied(true);
                setTimeout(() => setCopied(false), 1500);
              }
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
});

const MemoMarkdownBlock = React.memo(function MemoMarkdownBlock({
  content,
  components,
}: {
  content: string;
  components: Components;
}) {
  return (
    <ReactMarkdown remarkPlugins={REMARK_PLUGINS} components={components}>
      {content}
    </ReactMarkdown>
  );
});

function buildMarkdownComponents({
  streaming,
  lang,
  onOpenArtifact,
  onOpenWorkspaceFile,
  workspaceFilePaths,
  activeProjectId,
}: {
  streaming: boolean;
  lang: UiLang;
  onOpenArtifact?: (art: ArtifactItem) => void;
  onOpenWorkspaceFile?: (path: string) => void;
  workspaceFilePaths?: string[];
  activeProjectId?: string;
}): Components {
  return {
    code: ({ className, children }) => (
      <CodeBlock
        className={className}
        streaming={streaming}
        lang={lang}
        onOpenArtifact={onOpenArtifact}
        onOpenWorkspaceFile={onOpenWorkspaceFile}
        workspaceFilePaths={workspaceFilePaths}
      >
        {children}
      </CodeBlock>
    ),
    pre: ({ children }) => <>{children}</>,
    h1: ({ children }) => (
      <h1 className="mt-4 mb-1.5 first:mt-0 text-[1.18em] font-semibold tracking-tight text-[var(--text)]">
        {children}
      </h1>
    ),
    h2: ({ children }) => (
      <h2 className="mt-4 mb-1.5 first:mt-0 text-[1.06em] font-semibold tracking-tight text-[var(--text)]">
        {children}
      </h2>
    ),
    h3: ({ children }) => (
      <h3 className="mt-3 mb-1 first:mt-0 text-[0.98em] font-semibold tracking-tight text-[var(--text)]">
        {children}
      </h3>
    ),
    h4: ({ children }) => (
      <h4 className="mt-3 mb-1 first:mt-0 text-[0.95em] font-semibold text-[var(--text)]">
        {children}
      </h4>
    ),
    strong: ({ children }) => <strong className="font-semibold text-[var(--text)]">{children}</strong>,
    a: ({ href, children }) => {
      const clean = typeof href === "string" ? href.trim() : "";
      const safe = /^(https?:\/\/|mailto:|\/|#)/i.test(clean);
      if (!safe) {
        return <span className="text-[var(--text-2)]">{children}</span>;
      }
      return (
        <a
          href={clean}
          target="_blank"
          rel="noreferrer noopener"
          className="font-medium text-[var(--accent)] transition-colors hover:text-[var(--accent-hover)]"
        >
          {children}
        </a>
      );
    },
    img: ({ src, alt }) => {
      const s = typeof src === "string" ? src : "";
      const resolved = resolveChatImageSrc(s, activeProjectId);
      if (!resolved) {
        return (
          <span className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-xs text-[var(--muted)]">
            <ImageOff className="h-3.5 w-3.5" />
            {lang === "en" ? "blocked external image" : "внешнее изображение скрыто"} ({alt || "url"})
          </span>
        );
      }
      return (
        <img
          src={resolved}
          alt={alt || "attachment"}
          className="my-2 max-h-80 rounded-xl border border-[var(--border)] object-contain"
        />
      );
    },
    ul: ({ children }) => <ul className="list-disc space-y-1.5 pl-5 marker:text-[var(--muted)]">{children}</ul>,
    ol: ({ children }) => <ol className="list-decimal space-y-1.5 pl-5 marker:text-[var(--muted)]">{children}</ol>,
    li: ({ children }) => <li className="leading-[1.65]">{children}</li>,
    blockquote: ({ children }) => (
      <blockquote className="border-l-2 border-[var(--border-strong)] pl-3.5 text-[var(--text-2)]">
        {children}
      </blockquote>
    ),
    hr: () => <hr className="my-4 border-[var(--border)]/70" />,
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
  };
}

export const MarkdownView = React.memo(function MarkdownView({
  text,
  streaming = false,
  lang = "ru",
  onOpenArtifact,
  onOpenWorkspaceFile,
  workspaceFilePaths,
  activeProjectId,
}: {
  text: string;
  streaming?: boolean;
  lang?: UiLang;
  onOpenArtifact?: (art: ArtifactItem) => void;
  onOpenWorkspaceFile?: (path: string) => void;
  workspaceFilePaths?: string[];
  activeProjectId?: string;
}) {
  const smoothed = useSmoothStream(text, streaming);
  const showCaret = streaming && smoothed.length > 0;

  const staticComponents = useMemo(
    () =>
      buildMarkdownComponents({
        streaming: false,
        lang,
        onOpenArtifact,
        onOpenWorkspaceFile,
        workspaceFilePaths,
        activeProjectId,
      }),
    [lang, onOpenArtifact, onOpenWorkspaceFile, workspaceFilePaths, activeProjectId],
  );

  const activeComponents = useMemo(
    () =>
      buildMarkdownComponents({
        streaming: true,
        lang,
        onOpenArtifact,
        onOpenWorkspaceFile,
        workspaceFilePaths,
        activeProjectId,
      }),
    [lang, onOpenArtifact, onOpenWorkspaceFile, workspaceFilePaths, activeProjectId],
  );

  const blocks = useMemo(
    () => (streaming ? splitStreamingMarkdownBlocks(smoothed) : null),
    [streaming, smoothed],
  );

  return (
    <div
      className={`miyori-chat-prose space-y-3 text-[15px] leading-[1.68] text-[var(--text)] ${
        streaming ? "miyori-stream-active" : ""
      }`}
    >
      {streaming && blocks ? (
        <>
          {blocks.completed.map((blk, idx) => (
            <MemoMarkdownBlock key={idx} content={blk} components={staticComponents} />
          ))}
          {blocks.active && (
            <MemoMarkdownBlock content={closeOpenMarkdown(blocks.active)} components={activeComponents} />
          )}
        </>
      ) : (
        <MemoMarkdownBlock content={smoothed} components={staticComponents} />
      )}
      {showCaret && <span className="miyori-stream-caret" aria-hidden="true" />}
    </div>
  );
});
