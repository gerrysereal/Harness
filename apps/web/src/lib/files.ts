import { ApiError, readCsrfCookie } from "@/lib/api";

export interface FileItem {
  id: string;
  original_name: string;
  content_type: string;
  extension: string;
  size_bytes: number;
  total_tokens: number;
  chunk_count: number;
  status: string;
  created_at: string;
}

export interface SeenFileRecord {
  file_id: string;
  filename: string;
  chunks_shown: number[];
  total_chunks: number;
  tokens_shown: number;
  total_tokens: number;
  truncated: boolean;
  preview: string;
  via: string;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export async function uploadFileMultipart(file: File, csrfToken?: string): Promise<FileItem> {
  const form = new FormData();
  form.append("file", file);
  const csrf = csrfToken || readCsrfCookie();
  const res = await fetch(`${API_BASE}/files`, {
    method: "POST",
    credentials: "include",
    headers: csrf ? { "X-CSRF-Token": csrf } : undefined,
    body: form,
  });
  if (!res.ok) {
    const err = (await res.json().catch(() => null)) as { detail?: string } | null;
    throw new ApiError(res.status, err?.detail ?? `Upload failed (${res.status})`);
  }
  return (await res.json()) as FileItem;
}

export function formatChunkSummary(rec: SeenFileRecord): string {
  const shown = rec.chunks_shown.length;
  return `${shown}/${rec.total_chunks} bagian · ${rec.tokens_shown}/${rec.total_tokens} tok`;
}
