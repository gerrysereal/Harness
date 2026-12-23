"use client";

import { ReactNode, useState } from "react";

import { IconCheck, IconCopy } from "@/components/Icons";
import { isSafeHref, parseMarkdown } from "@/lib/markdown";

function CodeBlock({
  lang,
  code,
  copyLabel,
  copiedLabel,
}: {
  lang: string;
  code: string;
  copyLabel: string;
  copiedLabel: string;
}) {
  const [copied, setCopied] = useState(false);

  async function onCopy() {
    await navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  }

  return (
    <div
      className="my-3 overflow-hidden rounded-xl border"
      style={{ borderColor: "var(--border)", background: "var(--code-bg)", color: "var(--code-ink)" }}
    >
      <div
        className="flex items-center justify-between border-b px-3.5 py-2 text-xs"
        style={{ borderColor: "rgba(255,255,255,0.08)", background: "rgba(255,255,255,0.03)" }}
      >
        <span className="font-mono text-[11px] uppercase tracking-wide opacity-70">{lang}</span>
        <button
          type="button"
          onClick={onCopy}
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[11px] font-medium transition hover:bg-white/10"
        >
          {copied ? <IconCheck className="h-3.5 w-3.5" /> : <IconCopy className="h-3.5 w-3.5" />}
          {copied ? copiedLabel : copyLabel}
        </button>
      </div>
      <pre className="overflow-x-auto p-3.5 font-mono text-[13px] leading-relaxed">
        <code>{code}</code>
      </pre>
    </div>
  );
}

function renderInline(text: string): ReactNode[] {
  const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g;
  const nodes: ReactNode[] = [];
  let last = 0;
  let m: RegExpExecArray | null;
  let key = 0;
  while ((m = tokenRe.exec(text)) !== null) {
    if (m.index > last) nodes.push(text.slice(last, m.index));
    const tok = m[0];
    if (tok.startsWith("`")) {
      nodes.push(
        <code
          key={key++}
          className="rounded-md px-1.5 py-0.5 font-mono text-[0.88em]"
          style={{ background: "var(--surface-muted)" }}
        >
          {tok.slice(1, -1)}
        </code>,
      );
    } else if (tok.startsWith("**")) {
      nodes.push(<strong key={key++} className="font-semibold">{tok.slice(2, -2)}</strong>);
    } else {
      const linkMatch = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(tok);
      if (linkMatch && isSafeHref(linkMatch[2] ?? "")) {
        nodes.push(
          <a
            key={key++}
            href={linkMatch[2]}
            target="_blank"
            rel="noreferrer noopener"
            className="underline decoration-1 underline-offset-2"
            style={{ color: "var(--accent)" }}
          >
            {linkMatch[1]}
          </a>,
        );
      } else {
        nodes.push(tok);
      }
    }
    last = tokenRe.lastIndex;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function renderTextLines(content: string): ReactNode {
  const lines = content.split("\n");
  return lines.map((line, i) => {
    const trimmed = line.trim();
    if (!trimmed) return <div key={i} className="h-2" />;
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      return <hr key={i} className="my-3 border-t" style={{ borderColor: "var(--border)" }} />;
    }
    const headingMatch = /^(#{1,6})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      const level = headingMatch[1]?.length ?? 3;
      const headingText = headingMatch[2] ?? "";
      const cls =
        level === 1
          ? "mt-4 text-xl font-bold"
          : level === 2
            ? "mt-4 text-lg font-semibold"
            : level === 3
              ? "mt-3 text-base font-semibold"
              : "mt-2.5 text-sm font-semibold";
      return (
        <div key={i} className={cls} role="heading" aria-level={level}>
          {renderInline(headingText)}
        </div>
      );
    }
    if (trimmed.startsWith("> ")) {
      return (
        <blockquote
          key={i}
          className="my-1.5 border-l-2 pl-3 text-sm italic"
          style={{ borderColor: "var(--accent)", color: "var(--ink-muted)" }}
        >
          {renderInline(trimmed.slice(2))}
        </blockquote>
      );
    }
    if (/^[-*]\s+/.test(trimmed)) {
      return (
        <div key={i} className="flex gap-2 pl-1">
          <span style={{ color: "var(--accent)" }}>•</span>
          <span className="flex-1">{renderInline(trimmed.replace(/^[-*]\s+/, ""))}</span>
        </div>
      );
    }
    const numMatch = /^(\d+\.)\s+(.+)$/.exec(trimmed);
    if (numMatch) {
      return (
        <div key={i} className="flex gap-2 pl-1">
          <span className="shrink-0 font-medium" style={{ color: "var(--accent)" }}>
            {numMatch[1]}
          </span>
          <span className="flex-1">{renderInline(numMatch[2] ?? "")}</span>
        </div>
      );
    }
    return <p key={i} className="leading-7">{renderInline(line)}</p>;
  });
}

export function MarkdownView({
  content,
  copyLabel,
  copiedLabel,
}: {
  content: string;
  copyLabel: string;
  copiedLabel: string;
}) {
  const blocks = parseMarkdown(content);
  return (
    <div className="space-y-1.5 text-[15px] leading-7 break-words">
      {blocks.map((block, idx) =>
        block.type === "code" ? (
          <CodeBlock
            key={idx}
            lang={block.lang}
            code={block.code}
            copyLabel={copyLabel}
            copiedLabel={copiedLabel}
          />
        ) : (
          <div key={idx}>{renderTextLines(block.content)}</div>
        ),
      )}
    </div>
  );
}
