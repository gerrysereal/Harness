"use client";

import { useState } from "react";

import { SeenFileRecord, formatChunkSummary } from "@/lib/files";
import { Messages } from "@/lib/i18n";

export function ContextSeenCard({
  records,
  t,
}: {
  records: SeenFileRecord[];
  t: Messages;
}) {
  const [open, setOpen] = useState(false);
  if (records.length === 0) return null;

  return (
    <section
      className="rounded-xl border text-xs"
      style={{ background: "var(--surface)", borderColor: "var(--border)" }}
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between px-3 py-2 text-left font-medium"
      >
        <span>
          {t.modelSawTitle} ({records.length})
        </span>
        <span style={{ color: "var(--accent)" }}>{open ? "−" : "+"}</span>
      </button>
      {open && (
        <ul className="space-y-2 border-t px-3 py-2.5" style={{ borderColor: "var(--border)" }}>
          {records.map((rec, idx) => (
            <li
              key={`${rec.file_id}-${rec.via}-${idx}`}
              className="rounded-[var(--radius-sm)] p-2"
              style={{ background: "var(--surface-muted)" }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium">
                  {rec.filename}{" "}
                  <span style={{ color: "var(--ink-muted)" }}>({rec.via})</span>
                </span>
                <span
                  className="rounded px-1.5 py-0.5 text-[11px]"
                  style={{
                    background: "var(--surface)",
                    color: rec.truncated ? "var(--danger)" : "var(--ok)",
                  }}
                >
                  {rec.truncated ? t.truncatedLabel : t.fullLabel} · {formatChunkSummary(rec)}
                </span>
              </div>
              {rec.preview && (
                <pre
                  className="mt-1.5 max-h-24 overflow-y-auto whitespace-pre-wrap font-mono text-[11px]"
                  style={{ color: "var(--ink-muted)" }}
                >
                  {rec.preview}
                </pre>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
