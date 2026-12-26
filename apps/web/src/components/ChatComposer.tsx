"use client";

import { ChangeEvent, ClipboardEvent, DragEvent, FormEvent, KeyboardEvent, useState } from "react";

import { IconArrowUp, IconPaperclip, IconStop } from "@/components/Icons";
import { apiFetch } from "@/lib/api";
import { ModelPublic } from "@/lib/chat";
import { FileItem, uploadFileMultipart } from "@/lib/files";
import { Messages } from "@/lib/i18n";
import { KbCollection } from "@/lib/kb";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const ACCEPT_ATTR =
  ".png,.jpg,.jpeg,.webp,.gif,.txt,.md,.csv,.pdf,.docx,.py,.ts,.tsx,.js,.jsx,.json,.yaml,.yml,.sql,.html,.css";

const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "webp", "gif"]);

function isImageFile(f: FileItem): boolean {
  return IMAGE_EXTS.has((f.extension || "").toLowerCase());
}

export type EffortLevel = "low" | "medium" | "high";

interface ChatComposerProps {
  convId: string;
  csrf: string;
  input: string;
  onInputChange: (val: string) => void;
  onSubmit: (e: FormEvent) => void;
  onStop: () => void;
  streaming: boolean;
  models: ModelPublic[];
  selectedModel: string;
  onSelectModel: (id: string) => void;
  effort: EffortLevel;
  onSelectEffort: (effort: EffortLevel) => void;
  agentMode: boolean;
  onToggleAgentMode: () => void;
  kbCollections: KbCollection[];
  selectedKb: string;
  onSelectKb: (val: string) => void;
  attachedFiles: FileItem[];
  onFilesChanged: () => void;
  t: Messages;
}

export function ChatComposer({
  convId,
  csrf,
  input,
  onInputChange,
  onSubmit,
  onStop,
  streaming,
  models,
  selectedModel,
  onSelectModel,
  effort,
  onSelectEffort,
  agentMode,
  onToggleAgentMode,
  kbCollections,
  selectedKb,
  onSelectKb,
  attachedFiles,
  onFilesChanged,
  t,
}: ChatComposerProps) {
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [fileErr, setFileErr] = useState<string | null>(null);

  async function uploadAndAttach(picked: File) {
    setUploading(true);
    setFileErr(null);
    try {
      const up = await uploadFileMultipart(picked, csrf);
      await apiFetch<void>(`/conversations/${convId}/files/${up.id}`, {
        method: "POST",
        csrfToken: csrf,
      });
      onFilesChanged();
    } catch (err) {
      setFileErr(err instanceof Error ? err.message : "Upload error");
    } finally {
      setUploading(false);
    }
  }

  async function onPickFile(e: ChangeEvent<HTMLInputElement>) {
    const picked = e.target.files?.[0];
    e.target.value = "";
    if (!picked) return;
    await uploadAndAttach(picked);
  }

  function onPaste(e: ClipboardEvent<HTMLTextAreaElement>) {
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of Array.from(items)) {
      if (item.kind === "file" && item.type.startsWith("image/")) {
        const blob = item.getAsFile();
        if (!blob) continue;
        e.preventDefault();
        const ext = blob.type.split("/")[1]?.replace("jpeg", "jpg") || "png";
        const file = new File([blob], `screenshot-${Date.now()}.${ext}`, { type: blob.type });
        void uploadAndAttach(file);
        return;
      }
    }
  }

  function onDragOver(e: DragEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!dragging) setDragging(true);
  }

  function onDrop(e: DragEvent<HTMLFormElement>) {
    e.preventDefault();
    setDragging(false);
    const picked = e.dataTransfer?.files?.[0];
    if (picked) void uploadAndAttach(picked);
  }

  async function onDetach(fileId: string) {
    await apiFetch<void>(`/conversations/${convId}/files/${fileId}`, {
      method: "DELETE",
      csrfToken: csrf,
    });
    onFilesChanged();
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (input.trim() && !streaming && models.length > 0) {
        onSubmit(e as unknown as FormEvent);
      }
    }
  }

  return (
    <form
      onSubmit={onSubmit}
      onDragOver={onDragOver}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
      className="w-full rounded-[var(--radius-lg)] border p-3 transition-colors focus-within:border-[var(--accent)]"
      style={{
        background: "var(--surface)",
        borderColor: dragging ? "var(--accent)" : "var(--border-strong)",
        boxShadow: "var(--shadow-composer)",
      }}
    >
      {attachedFiles.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {attachedFiles.map((f) => (
            <span
              key={f.id}
              className="inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1 text-xs"
              style={{ background: "var(--surface-muted)", borderColor: "var(--border)" }}
            >
              {isImageFile(f) && (
                /* eslint-disable-next-line @next/next/no-img-element */
                <img
                  src={`${API_BASE}/files/${f.id}/content`}
                  alt={f.original_name}
                  className="h-6 w-6 rounded object-cover"
                />
              )}
              <span className="max-w-40 truncate font-medium">{f.original_name}</span>
              <span style={{ color: "var(--ink-muted)" }}>
                {isImageFile(f) ? "IMG" : `${f.total_tokens} tok`}
              </span>
              <button
                type="button"
                onClick={() => void onDetach(f.id)}
                aria-label={t.detach}
                className="ml-0.5 rounded-full px-1 hover:opacity-70"
                style={{ color: "var(--ink-muted)" }}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      )}

      <textarea
        rows={2}
        value={input}
        onChange={(e) => onInputChange(e.target.value)}
        onKeyDown={onKeyDown}
        onPaste={onPaste}
        placeholder={t.composerPlaceholder}
        className="max-h-44 w-full resize-none bg-transparent px-1.5 py-1 text-[15px] leading-6 outline-none placeholder:text-[var(--ink-muted)]"
      />

      {fileErr && (
        <p className="mt-1 px-1.5 text-xs" style={{ color: "var(--danger)" }}>
          {fileErr}
        </p>
      )}

      <div
        className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t pt-2.5"
        style={{ borderColor: "var(--border)" }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedModel}
            onChange={(e) => onSelectModel(e.target.value)}
            disabled={models.length === 0 || streaming}
            className="rounded-[var(--radius-sm)] border px-3 py-1.5 text-xs font-medium outline-none transition"
            style={{
              background: "var(--surface-muted)",
              borderColor: "var(--border)",
              color: "var(--ink)",
            }}
          >
            {models.length === 0 ? (
              <option value="">{t.noModels}</option>
            ) : (
              <>
                {models.length >= 2 && (
                  <optgroup label="Smart Router">
                    <option value="auto">Auto (Smart Router)</option>
                  </optgroup>
                )}
                {Object.entries(
                  models.reduce<Record<string, ModelPublic[]>>((acc, m) => {
                    const group = m.provider_name || "Models";
                    (acc[group] ??= []).push(m);
                    return acc;
                  }, {}),
                ).map(([group, items]) => (
                  <optgroup key={group} label={group}>
                    {items.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.display_name}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </>
            )}
          </select>

          <div
            className="inline-flex items-center rounded-[var(--radius-sm)] border p-0.5 text-[11px] font-medium"
            style={{ background: "var(--surface-muted)", borderColor: "var(--border)" }}
            role="group"
            aria-label="Effort"
            title="Low: hemat token · Med: seimbang · High: mendalam"
          >
            {(
              [
                ["low", "Low"],
                ["medium", "Med"],
                ["high", "High"],
              ] as const
            ).map(([lvl, label]) => (
              <button
                key={lvl}
                type="button"
                disabled={streaming}
                onClick={() => onSelectEffort(lvl)}
                aria-pressed={effort === lvl}
                className="rounded-[4px] px-2.5 py-1 transition disabled:opacity-50"
                style={{
                  background: effort === lvl ? "var(--surface)" : "transparent",
                  color: effort === lvl ? "var(--accent)" : "var(--ink-muted)",
                }}
              >
                {label}
              </button>
            ))}
          </div>

          <button
            type="button"
            disabled={streaming}
            onClick={onToggleAgentMode}
            aria-pressed={agentMode}
            title="Mode Agent (Plan → Execute → Verify): pecah tugas kompleks menjadi 2-3 langkah terverifikasi"
            className="rounded-[var(--radius-sm)] border px-3 py-1.5 text-xs font-medium transition disabled:opacity-50"
            style={{
              background: agentMode ? "var(--accent-soft)" : "var(--surface-muted)",
              borderColor: agentMode ? "var(--accent)" : "var(--border)",
              color: agentMode ? "var(--accent)" : "var(--ink-muted)",
            }}
          >
            {agentMode ? "Agent: ON" : "Agent"}
          </button>

          {kbCollections.length > 0 && (
            <select
              value={selectedKb}
              onChange={(e) => onSelectKb(e.target.value)}
              disabled={streaming}
              title="Gunakan Knowledge Base (RAG) untuk menjawab dari dokumen tersimpan"
              className="rounded-[var(--radius-sm)] border px-3 py-1.5 text-xs font-medium outline-none transition"
              style={{
                background: selectedKb ? "var(--accent-soft)" : "var(--surface-muted)",
                borderColor: selectedKb ? "var(--accent)" : "var(--border)",
                color: selectedKb ? "var(--accent)" : "var(--ink-muted)",
              }}
            >
              <option value="">KB: Off</option>
              <option value="all">KB: Semua Koleksi</option>
              {kbCollections.map((c) => (
                <option key={c.id} value={c.id}>
                  KB: {c.name} ({c.doc_count})
                </option>
              ))}
            </select>
          )}

          <label
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-[var(--radius-sm)] border px-3 py-1.5 text-xs font-medium transition hover:opacity-80"
            style={{
              background: "var(--surface-muted)",
              borderColor: "var(--border)",
              color: "var(--ink-muted)",
            }}
          >
            <IconPaperclip className="h-3.5 w-3.5" />
            <span>{uploading ? t.uploading : t.attachFile}</span>
            <input
              type="file"
              accept={ACCEPT_ATTR}
              disabled={uploading}
              onChange={onPickFile}
              className="hidden"
            />
          </label>
        </div>

        {streaming ? (
          <button
            type="button"
            onClick={onStop}
            aria-label={t.stop}
            className="inline-flex h-9 w-9 items-center justify-center rounded-[var(--radius-sm)] transition hover:opacity-90"
            style={{ background: "var(--danger)", color: "#fff" }}
          >
            <IconStop className="h-4 w-4" />
          </button>
        ) : (
          <button
            type="submit"
            aria-label={t.send}
            disabled={!input.trim() || models.length === 0}
            className="inline-flex h-9 w-9 items-center justify-center rounded-[var(--radius-sm)] transition hover:opacity-90 disabled:opacity-35"
            style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
          >
            <IconArrowUp className="h-4 w-4" />
          </button>
        )}
      </div>
    </form>
  );
}
