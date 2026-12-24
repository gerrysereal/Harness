"use client";

import Link from "next/link";
import { ChangeEvent, FormEvent, useCallback, useEffect, useState } from "react";

import { HarnessMark, IconTrash } from "@/components/Icons";
import { AuthResponse, apiFetch } from "@/lib/api";
import { KbCollection, KbDocument, KbSearchHit, uploadKbFile } from "@/lib/kb";
import { applyTheme, readInitialTheme } from "@/lib/theme";

const KB_ACCEPT = ".txt,.md,.csv,.pdf,.docx,.py,.ts,.tsx,.js,.jsx,.json,.yaml,.yml,.sql,.html,.css";

export function KnowledgeBaseView() {
  const [csrf, setCsrf] = useState("");
  const [isAdmin, setIsAdmin] = useState(false);
  const [collections, setCollections] = useState<KbCollection[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [docs, setDocs] = useState<KbDocument[]>([]);
  const [colName, setColName] = useState("");
  const [colDesc, setColDesc] = useState("");
  const [colGlobal, setColGlobal] = useState(false);
  const [noteTitle, setNoteTitle] = useState("");
  const [noteContent, setNoteContent] = useState("");
  const [uploading, setUploading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [hits, setHits] = useState<KbSearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadCollections = useCallback(async () => {
    const list = await apiFetch<KbCollection[]>("/kb/collections");
    setCollections(list);
    setSelectedId((prev) => (prev && list.some((c) => c.id === prev) ? prev : (list[0]?.id ?? null)));
  }, []);

  const loadDocs = useCallback(async (colId: string | null) => {
    if (!colId) {
      setDocs([]);
      return;
    }
    const list = await apiFetch<KbDocument[]>(`/kb/collections/${colId}/documents`);
    setDocs(list);
  }, []);

  useEffect(() => {
    applyTheme(readInitialTheme());
    let active = true;
    (async () => {
      try {
        const me = await apiFetch<AuthResponse>("/auth/me");
        if (!active) return;
        setCsrf(me.csrf_token);
        setIsAdmin(me.user.role === "admin");
        await loadCollections();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Gagal memuat Knowledge Base");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [loadCollections]);

  useEffect(() => {
    void loadDocs(selectedId);
  }, [selectedId, loadDocs]);

  const activeCol = collections.find((c) => c.id === selectedId) ?? null;

  async function onCreateCollection(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const created = await apiFetch<KbCollection>("/kb/collections", {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({
          name: colName.trim(),
          description: colDesc.trim(),
          is_global: isAdmin && colGlobal,
        }),
      });
      setColName("");
      setColDesc("");
      setColGlobal(false);
      await loadCollections();
      setSelectedId(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal membuat koleksi");
    }
  }

  async function onDeleteCollection(id: string) {
    setError(null);
    try {
      await apiFetch<void>(`/kb/collections/${id}`, { method: "DELETE", csrfToken: csrf });
      await loadCollections();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal menghapus koleksi");
    }
  }

  async function onAddNote(e: FormEvent) {
    e.preventDefault();
    if (!activeCol) return;
    setError(null);
    try {
      await apiFetch<KbDocument>(`/kb/collections/${activeCol.id}/notes`, {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({ title: noteTitle.trim(), content: noteContent.trim() }),
      });
      setNoteTitle("");
      setNoteContent("");
      await Promise.all([loadCollections(), loadDocs(activeCol.id)]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal menyimpan catatan");
    }
  }

  async function onUploadFile(e: ChangeEvent<HTMLInputElement>) {
    const picked = e.target.files?.[0];
    e.target.value = "";
    if (!picked || !activeCol) return;
    setUploading(true);
    setError(null);
    try {
      await uploadKbFile(activeCol.id, picked, csrf);
      await Promise.all([loadCollections(), loadDocs(activeCol.id)]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal mengunggah dokumen");
    } finally {
      setUploading(false);
    }
  }

  async function onDeleteDoc(docId: string) {
    if (!activeCol) return;
    setError(null);
    try {
      await apiFetch<void>(`/kb/collections/${activeCol.id}/documents/${docId}`, {
        method: "DELETE",
        csrfToken: csrf,
      });
      await Promise.all([loadCollections(), loadDocs(activeCol.id)]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal menghapus dokumen");
    }
  }

  async function onSearch(e: FormEvent) {
    e.preventDefault();
    if (!searchQuery.trim()) return;
    setSearching(true);
    setError(null);
    try {
      const res = await apiFetch<KbSearchHit[]>("/kb/search", {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({
          query: searchQuery.trim(),
          collection_ids: selectedId ? [selectedId] : [],
          top_k: 4,
        }),
      });
      setHits(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Pencarian gagal");
    } finally {
      setSearching(false);
    }
  }

  if (loading) {
    return (
      <main className="mx-auto max-w-5xl p-8 text-sm" style={{ color: "var(--ink-muted)" }}>
        Memuat Knowledge Base...
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-5xl space-y-6 px-5 py-8 text-xs">
      <header
        className="flex items-center justify-between border-b pb-4"
        style={{ borderColor: "var(--border)" }}
      >
        <div className="flex items-center gap-2.5">
          <HarnessMark className="h-7 w-7" />
          <div>
            <h1 className="text-lg font-semibold tracking-tight">Knowledge Base &amp; RAG Engine</h1>
            <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
              Simpan SOP, dokumentasi, atau catatan permanen agar AI menjawab akurat lengkap dengan sitasi [KB-1].
            </p>
          </div>
        </div>
        <Link
          href="/"
          className="rounded-xl border px-3 py-1.5 font-medium transition hover:bg-[var(--surface-muted)]"
          style={{ borderColor: "var(--border)", color: "var(--accent)" }}
        >
          Kembali ke obrolan
        </Link>
      </header>

      {error && (
        <div
          className="rounded-xl border px-4 py-3 text-xs"
          style={{ background: "var(--danger-soft)", borderColor: "var(--danger)", color: "var(--danger)" }}
        >
          {error}
        </div>
      )}

      <div className="grid gap-6 md:grid-cols-3">
        <section className="space-y-4 md:col-span-1">
          <form
            onSubmit={onCreateCollection}
            className="space-y-2.5 rounded-2xl border p-4"
            style={{ background: "var(--surface)", borderColor: "var(--border)" }}
          >
            <h2 className="text-sm font-semibold">Koleksi Baru</h2>
            <input
              required
              value={colName}
              onChange={(e) => setColName(e.target.value)}
              placeholder="Nama koleksi (mis. SOP DevOps)"
              className="w-full rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
              style={{ background: "var(--bg)", borderColor: "var(--border)" }}
            />
            <input
              value={colDesc}
              onChange={(e) => setColDesc(e.target.value)}
              placeholder="Deskripsi singkat (opsional)"
              className="w-full rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
              style={{ background: "var(--bg)", borderColor: "var(--border)" }}
            />
            {isAdmin && (
              <label className="flex cursor-pointer items-center gap-2">
                <input
                  type="checkbox"
                  checked={colGlobal}
                  onChange={(e) => setColGlobal(e.target.checked)}
                />
                <span>Global (bisa dipakai semua user)</span>
              </label>
            )}
            <button
              type="submit"
              className="w-full rounded-xl px-4 py-2 font-semibold transition hover:opacity-90"
              style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
            >
              Buat Koleksi
            </button>
          </form>

          <div className="space-y-2">
            {collections.length === 0 ? (
              <p className="rounded-xl border p-4 text-center" style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}>
                Belum ada koleksi. Buat satu untuk mulai memakai RAG.
              </p>
            ) : (
              collections.map((c) => {
                const selected = c.id === selectedId;
                return (
                  <div
                    key={c.id}
                    className="flex items-start justify-between gap-2 rounded-2xl border p-3.5 transition"
                    style={{
                      background: selected ? "var(--surface-muted)" : "var(--surface)",
                      borderColor: selected ? "var(--accent)" : "var(--border)",
                    }}
                  >
                    <button
                      type="button"
                      onClick={() => setSelectedId(c.id)}
                      className="min-w-0 flex-1 text-left"
                    >
                      <p className="font-semibold">
                        {c.name}{" "}
                        <span
                          className="rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                          style={{ background: "var(--bg)", color: c.is_global ? "var(--accent)" : "var(--ink-muted)" }}
                        >
                          {c.is_global ? "Global" : "Pribadi"}
                        </span>
                      </p>
                      {c.description && (
                        <p className="mt-0.5 truncate" style={{ color: "var(--ink-muted)" }}>
                          {c.description}
                        </p>
                      )}
                      <p className="mt-1 font-mono text-[11px]" style={{ color: "var(--ink-muted)" }}>
                        {c.doc_count} dok · {c.chunk_count} chunk
                      </p>
                    </button>
                    {c.can_edit && (
                      <button
                        type="button"
                        onClick={() => void onDeleteCollection(c.id)}
                        aria-label="Hapus koleksi"
                        className="rounded-lg p-1 hover:bg-[var(--danger-soft)]"
                        style={{ color: "var(--danger)" }}
                      >
                        <IconTrash className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </section>

        <section className="space-y-4 md:col-span-2">
          {activeCol ? (
            <>
              {activeCol.can_edit && (
                <div
                  className="space-y-3 rounded-2xl border p-5"
                  style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-sm font-semibold">Tambah Dokumen ke “{activeCol.name}”</h2>
                    <label
                      className="cursor-pointer rounded-xl border px-3 py-1.5 font-medium transition hover:border-[var(--accent)]"
                      style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--accent)" }}
                    >
                      {uploading ? "Mengunggah..." : "Upload File (PDF/DOCX/MD/Kode)"}
                      <input
                        type="file"
                        accept={KB_ACCEPT}
                        disabled={uploading}
                        onChange={onUploadFile}
                        className="hidden"
                      />
                    </label>
                  </div>
                  <form onSubmit={onAddNote} className="space-y-2.5">
                    <input
                      required
                      value={noteTitle}
                      onChange={(e) => setNoteTitle(e.target.value)}
                      placeholder="Judul catatan / dokumen (mis. Panduan Deploy Runara)"
                      className="w-full rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
                      style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                    />
                    <textarea
                      required
                      rows={4}
                      value={noteContent}
                      onChange={(e) => setNoteContent(e.target.value)}
                      placeholder="Tempel teks SOP, dokumentasi API, atau catatan Markdown di sini..."
                      className="w-full rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
                      style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                    />
                    <button
                      type="submit"
                      className="rounded-xl px-4 py-2 font-semibold transition hover:opacity-90"
                      style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
                    >
                      Simpan &amp; Indeks Catatan
                    </button>
                  </form>
                </div>
              )}

              <div
                className="space-y-2.5 rounded-2xl border p-5"
                style={{ background: "var(--surface)", borderColor: "var(--border)" }}
              >
                <h2 className="text-sm font-semibold">Dokumen Terindeks ({docs.length})</h2>
                {docs.length === 0 ? (
                  <p style={{ color: "var(--ink-muted)" }}>Belum ada dokumen di koleksi ini.</p>
                ) : (
                  <ul className="divide-y" style={{ borderColor: "var(--border)" }}>
                    {docs.map((d) => (
                      <li key={d.id} className="flex items-center justify-between gap-3 py-2.5">
                        <div>
                          <p className="font-medium">{d.title}</p>
                          <p className="font-mono text-[11px]" style={{ color: "var(--ink-muted)" }}>
                            {d.source_type} · {d.chunk_count} chunk · {d.total_tokens.toLocaleString()} tok
                          </p>
                        </div>
                        {activeCol.can_edit && (
                          <button
                            type="button"
                            onClick={() => void onDeleteDoc(d.id)}
                            aria-label="Hapus dokumen"
                            className="rounded-lg p-1.5 hover:bg-[var(--danger-soft)]"
                            style={{ color: "var(--danger)" }}
                          >
                            <IconTrash className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div
                className="space-y-3 rounded-2xl border p-5"
                style={{ background: "var(--surface)", borderColor: "var(--border)" }}
              >
                <h2 className="text-sm font-semibold">Uji Pencarian Hybrid RAG</h2>
                <form onSubmit={onSearch} className="flex gap-2">
                  <input
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Coba ketik pertanyaan untuk menguji chunk yang diambil..."
                    className="flex-1 rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
                    style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                  />
                  <button
                    type="submit"
                    disabled={searching}
                    className="rounded-xl px-4 py-2 font-semibold transition hover:opacity-90"
                    style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
                  >
                    {searching ? "Mencari..." : "Cari"}
                  </button>
                </form>
                {hits.length > 0 && (
                  <ul className="space-y-2">
                    {hits.map((h) => (
                      <li
                        key={`${h.document_id}:${h.chunk_index}`}
                        className="rounded-xl border p-3"
                        style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                      >
                        <div className="flex items-center justify-between gap-2 font-mono text-[11px]">
                          <span style={{ color: "var(--accent)" }}>
                            [{h.citation}] {h.document_title} (#{h.chunk_index})
                          </span>
                          <span style={{ color: "var(--ok)" }}>{Math.round(h.score * 100)}%</span>
                        </div>
                        <p className="mt-1 leading-relaxed" style={{ color: "var(--ink-muted)" }}>
                          {h.preview}
                        </p>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </>
          ) : (
            <div
              className="rounded-2xl border p-8 text-center"
              style={{ background: "var(--surface)", borderColor: "var(--border)", color: "var(--ink-muted)" }}
            >
              Pilih atau buat koleksi Knowledge Base di sebelah kiri.
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
