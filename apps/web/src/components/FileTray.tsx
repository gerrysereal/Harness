"use client";

import { ChangeEvent, useState } from "react";

import { apiFetch } from "@/lib/api";
import { FileItem, uploadFileMultipart } from "@/lib/files";
import { Messages } from "@/lib/i18n";

const ACCEPT_ATTR =
  ".png,.jpg,.jpeg,.webp,.gif,.txt,.md,.csv,.pdf,.docx,.py,.ts,.tsx,.js,.jsx,.json,.yaml,.yml,.sql,.html,.css";

export function FileTray({
  convId,
  csrf,
  files,
  onChanged,
  t,
}: {
  convId: string;
  csrf: string;
  files: FileItem[];
  onChanged: () => void;
  t: Messages;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function onPick(e: ChangeEvent<HTMLInputElement>) {
    const picked = e.target.files?.[0];
    e.target.value = "";
    if (!picked) return;
    setBusy(true);
    setErr(null);
    try {
      const uploaded = await uploadFileMultipart(picked, csrf);
      await apiFetch<void>(`/conversations/${convId}/files/${uploaded.id}`, {
        method: "POST",
        csrfToken: csrf,
      });
      onChanged();
    } catch (error) {
      setErr(error instanceof Error ? error.message : "Upload error");
    } finally {
      setBusy(false);
    }
  }

  async function onDetach(fileId: string) {
    await apiFetch<void>(`/conversations/${convId}/files/${fileId}`, {
      method: "DELETE",
      csrfToken: csrf,
    });
    onChanged();
  }

  return (
    <div
      className="flex flex-wrap items-center gap-2 border-b px-4 py-2 text-xs"
      style={{ borderColor: "var(--border)", background: "var(--bg)" }}
    >
      <label
        className="cursor-pointer rounded-[var(--radius-sm)] border px-2.5 py-1 font-medium"
        style={{ borderColor: "var(--border)", color: "var(--accent)" }}
      >
        {busy ? t.uploading : `+ ${t.attachFile}`}
        <input
          type="file"
          accept={ACCEPT_ATTR}
          disabled={busy}
          onChange={onPick}
          className="hidden"
        />
      </label>
      {files.map((f) => (
        <span
          key={f.id}
          className="inline-flex items-center gap-1.5 rounded-[var(--radius-sm)] border px-2 py-1"
          style={{ background: "var(--surface)", borderColor: "var(--border)" }}
        >
          <span className="max-w-40 truncate">{f.original_name}</span>
          <span style={{ color: "var(--ink-muted)" }}>{f.total_tokens} tok</span>
          <button
            type="button"
            onClick={() => void onDetach(f.id)}
            aria-label={t.detach}
            style={{ color: "var(--danger)" }}
          >
            ×
          </button>
        </span>
      ))}
      {err && <span style={{ color: "var(--danger)" }}>{err}</span>}
    </div>
  );
}
