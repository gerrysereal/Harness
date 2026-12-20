"use client";

import { FormEvent, useState } from "react";

import { IconRefresh, IconTrash } from "@/components/Icons";
import { AdminProvider, ProviderSyncResult } from "@/lib/admin";
import { apiFetch } from "@/lib/api";
import { Messages } from "@/lib/i18n";

export function AdminProvidersTab({
  csrf,
  providers,
  onChanged,
  onError,
  t,
}: {
  csrf: string;
  providers: AdminProvider[];
  onChanged: () => Promise<void>;
  onError: (msg: string | null) => void;
  t: Messages;
}) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"auto" | "ollama" | "openai">("auto");
  const [baseUrl, setBaseUrl] = useState("http://127.0.0.1:11434/v1");
  const [apiKey, setApiKey] = useState("");
  const [concurrency, setConcurrency] = useState(1);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function onAdd(e: FormEvent) {
    e.preventDefault();
    setBusyId("new");
    setNotice(null);
    onError(null);
    try {
      const res = await apiFetch<ProviderSyncResult>("/admin/providers", {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({
          name: name.trim(),
          kind,
          base_url: baseUrl.trim(),
          api_key: apiKey.trim(),
          default_concurrency: concurrency,
          auto_sync: true,
        }),
      });
      setName("");
      setApiKey("");
      if (res.error) onError(res.error);
      else setNotice(`Synced ${res.synced} model (+${res.added} baru, ${res.updated} diperbarui).`);
      await onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to add provider");
    } finally {
      setBusyId(null);
    }
  }

  async function onSync(id: string) {
    setBusyId(id);
    setNotice(null);
    onError(null);
    try {
      const res = await apiFetch<ProviderSyncResult>(`/admin/providers/${id}/sync`, {
        method: "POST",
        csrfToken: csrf,
      });
      if (res.error) onError(res.error);
      else setNotice(`Synced ${res.synced} model (+${res.added} baru, ${res.disabled} nonaktif).`);
      await onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Sync failed");
    } finally {
      setBusyId(null);
    }
  }

  async function onDelete(id: string) {
    await apiFetch<void>(`/admin/providers/${id}`, { method: "DELETE", csrfToken: csrf });
    await onChanged();
  }

  return (
    <section className="space-y-4">
      <form
        onSubmit={onAdd}
        className="grid gap-3 rounded-2xl border p-5 text-xs sm:grid-cols-2"
        style={{
          background: "var(--surface)",
          borderColor: "var(--border)",
          boxShadow: "var(--shadow-composer)",
        }}
      >
        <input
          required
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Nama Provider (mis. Ollama Lokal / OpenRouter / DeepSeek)"
          className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
          style={{ background: "var(--bg)", borderColor: "var(--border)" }}
        />
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value as "auto" | "ollama" | "openai")}
          className="rounded-xl border px-3 py-2 outline-none"
          style={{ background: "var(--bg)", borderColor: "var(--border)" }}
        >
          <option value="auto">Auto-detect (Ollama / OpenAI API)</option>
          <option value="ollama">Ollama (auto baca /api/tags & /api/ps)</option>
          <option value="openai">OpenAI-compatible (/v1/models)</option>
        </select>
        <input
          required
          value={baseUrl}
          onChange={(e) => setBaseUrl(e.target.value)}
          placeholder="Base URL (e.g. https://api.openrouter.ai/api/v1)"
          className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
          style={{ background: "var(--bg)", borderColor: "var(--border)" }}
        />
        <input
          type="password"
          value={apiKey}
          onChange={(e) => setApiKey(e.target.value)}
          placeholder="API Key (opsional, terenkripsi)"
          className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
          style={{ background: "var(--bg)", borderColor: "var(--border)" }}
        />
        <div className="flex items-center justify-between gap-3 sm:col-span-2">
          <label className="flex items-center gap-2">
            <span style={{ color: "var(--ink-muted)" }}>Concurrency</span>
            <input
              type="number"
              min={1}
              max={100}
              value={concurrency}
              onChange={(e) => setConcurrency(Number(e.target.value) || 1)}
              className="w-20 rounded-xl border px-2.5 py-1.5 font-mono"
              style={{ background: "var(--bg)", borderColor: "var(--border)" }}
            />
          </label>
          <button
            type="submit"
            disabled={busyId === "new"}
            className="rounded-xl px-5 py-2 font-semibold transition hover:opacity-90 disabled:opacity-60"
            style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
          >
            {busyId === "new" ? t.syncing : t.addAndSync}
          </button>
        </div>
      </form>

      {notice && (
        <p className="rounded-xl border px-4 py-2.5 text-xs" style={{ borderColor: "var(--ok)", color: "var(--ok)" }}>
          {notice}
        </p>
      )}

      <ul className="space-y-2.5 text-xs">
        {providers.map((p) => (
          <li
            key={p.id}
            className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border p-4"
            style={{ background: "var(--surface)", borderColor: "var(--border)" }}
          >
            <div>
              <p className="text-sm font-semibold">
                {p.name}{" "}
                <span className="rounded-full px-2 py-0.5 text-[11px] font-normal" style={{ background: "var(--surface-muted)", color: "var(--ink-muted)" }}>
                  {p.kind} · {p.model_count} model
                </span>
              </p>
              <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
                {p.base_url} · conc {p.default_concurrency} · auto-sync {p.auto_sync ? "ON" : "OFF"}
              </p>
              {p.last_error && (
                <p className="mt-1" style={{ color: "var(--danger)" }}>
                  {p.last_error}
                </p>
              )}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={busyId === p.id}
                onClick={() => void onSync(p.id)}
                className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 font-medium transition hover:border-[var(--accent)]"
                style={{ borderColor: "var(--border)", color: "var(--accent)" }}
              >
                <IconRefresh className={`h-3.5 w-3.5 ${busyId === p.id ? "animate-spin" : ""}`} />
                {busyId === p.id ? t.syncing : t.syncNow}
              </button>
              <button
                type="button"
                onClick={() => void onDelete(p.id)}
                aria-label={t.deleteLabel}
                className="rounded-lg p-1.5 transition hover:bg-[var(--danger-soft)]"
                style={{ color: "var(--danger)" }}
              >
                <IconTrash className="h-4 w-4" />
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
