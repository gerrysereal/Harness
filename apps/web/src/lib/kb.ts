import { ApiError, readCsrfCookie } from "@/lib/api";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export interface KbCollection {
  id: string;
  name: string;
  description: string;
  is_global: boolean;
  can_edit: boolean;
  doc_count: number;
  chunk_count: number;
  created_at: string;
}

export interface KbDocument {
  id: string;
  collection_id: string;
  title: string;
  source_type: string;
  chunk_count: number;
  total_tokens: number;
  created_at: string;
}

export interface KbSearchHit {
  citation: string;
  collection_id: string;
  collection_name: string;
  document_id: string;
  document_title: string;
  chunk_index: number;
  score: number;
  token_count: number;
  preview: string;
}

export async function uploadKbFile(
  collectionId: string,
  file: File,
  csrfToken?: string,
): Promise<KbDocument> {
  const form = new FormData();
  form.append("file", file);
  const csrf = csrfToken || readCsrfCookie();
  const res = await fetch(`${API_BASE}/kb/collections/${collectionId}/files`, {
    method: "POST",
    credentials: "include",
    headers: csrf ? { "X-CSRF-Token": csrf } : {},
    body: form,
  });
  if (!res.ok) {
    const err = (await res.json().catch(() => null)) as { detail?: string } | null;
    throw new ApiError(res.status, err?.detail ?? `Upload KB gagal (${res.status})`);
  }
  return (await res.json()) as KbDocument;
}
