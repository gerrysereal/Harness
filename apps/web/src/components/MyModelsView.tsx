"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";

import { HarnessMark, IconTrash } from "@/components/Icons";
import { AuthResponse, apiFetch } from "@/lib/api";
import { Locale, getMessages } from "@/lib/i18n";
import { applyTheme, readInitialTheme } from "@/lib/theme";

interface DiscoveredItem {
  id: string;
  display_name: string;
  group: string;
  context_limit: number;
  max_output: number;
  supports_tools: boolean;
}

interface UserModelItem {
  id: string;
  upstream_model_id: string;
  display_name: string;
  group_name: string;
  base_url: string;
  has_api_key: boolean;
  context_limit: number;
  max_output: number;
  supports_tools: boolean;
  enabled: boolean;
}

export function MyModelsView() {
  const [csrf, setCsrf] = useState("");
  const [locale, setLocale] = useState<Locale>("id");
  const [models, setModels] = useState<UserModelItem[]>([]);
  const [baseUrl, setBaseUrl] = useState("https://openrouter.ai/api/v1");
  const [apiKey, setApiKey] = useState("");
  const [groupName, setGroupName] = useState("");
  const [discovered, setDiscovered] = useState<DiscoveredItem[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [discovering, setDiscovering] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const t = getMessages(locale);

  useEffect(() => {
    applyTheme(readInitialTheme());
  }, []);

  const loadModels = useCallback(async () => {
    const list = await apiFetch<UserModelItem[]>("/my-models");
    setModels(list);
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const me = await apiFetch<AuthResponse>("/auth/me");
        if (!active) return;
        setCsrf(me.csrf_token);
        setLocale(me.user.locale);
        await loadModels();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Unauthorized");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [loadModels]);

  async function onDiscover() {
    setDiscovering(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiFetch<{ models: DiscoveredItem[] }>("/my-models/discover", {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({ base_url: baseUrl.trim(), api_key: apiKey.trim() }),
      });
      setDiscovered(res.models);
      setSelectedIds(new Set());
      if (res.models.length === 0) {
        setNotice("Tidak ada model chat yang ditemukan di endpoint ini.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal mengambil daftar model");
    } finally {
      setDiscovering(false);
    }
  }

  function toggleOne(id: string) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleGroup(items: DiscoveredItem[]) {
    const allSelected = items.every((m) => selectedIds.has(m.id));
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const m of items) {
        if (allSelected) next.delete(m.id);
        else next.add(m.id);
      }
      return next;
    });
  }

  async function onSaveSelected(e: FormEvent) {
    e.preventDefault();
    const chosen = discovered.filter((m) => selectedIds.has(m.id));
    if (chosen.length === 0) return;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      await apiFetch<UserModelItem[]>("/my-models/batch", {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({
          base_url: baseUrl.trim(),
          api_key: apiKey.trim(),
          group_name: groupName.trim(),
          models: chosen.map((m) => ({
            id: m.id,
            display_name: m.display_name,
            group_name: groupName.trim() || m.group,
            context_limit: m.context_limit,
            max_output: m.max_output,
            supports_tools: m.supports_tools,
          })),
        }),
      });
      setNotice(`Berhasil menambahkan ${chosen.length} model pribadi!`);
      setSelectedIds(new Set());
      await loadModels();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal menyimpan model");
    } finally {
      setSaving(false);
    }
  }

  async function onToggleEnabled(m: UserModelItem) {
    await apiFetch(`/my-models/${encodeURIComponent(m.id)}`, {
      method: "PATCH",
      csrfToken: csrf,
      body: JSON.stringify({ enabled: !m.enabled }),
    });
    await loadModels();
  }

  async function onDelete(m: UserModelItem) {
    await apiFetch(`/my-models/${encodeURIComponent(m.id)}`, {
      method: "DELETE",
      csrfToken: csrf,
    });
    await loadModels();
  }

  const groupedDiscovered = discovered.reduce<Record<string, DiscoveredItem[]>>((acc, item) => {
    (acc[item.group] ??= []).push(item);
    return acc;
  }, {});

  const groupedSaved = models.reduce<Record<string, UserModelItem[]>>((acc, item) => {
    (acc[item.group_name] ??= []).push(item);
    return acc;
  }, {});

  if (loading) {
    return (
      <main className="mx-auto max-w-4xl p-6 text-sm" style={{ color: "var(--ink-muted)" }}>
        {t.loading}
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-4xl space-y-6 px-5 py-8">
      <header
        className="flex items-center justify-between border-b pb-4"
        style={{ borderColor: "var(--border)" }}
      >
        <div className="flex items-center gap-2.5">
          <HarnessMark className="h-7 w-7" />
          <div>
            <h1 className="text-lg font-semibold tracking-tight">API & Model Pribadi (BYOK)</h1>
            <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
              Tambahkan API OpenAI-compatible milikmu sendiri — terenkripsi & hanya bisa dipakai akunmu.
            </p>
          </div>
        </div>
        <Link
          href="/"
          className="rounded-xl border px-3 py-1.5 text-xs font-medium transition hover:bg-[var(--surface-muted)]"
          style={{ borderColor: "var(--border)", color: "var(--accent)" }}
        >
          {t.backToChat}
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
      {notice && (
        <div
          className="rounded-xl border px-4 py-3 text-xs"
          style={{ background: "var(--accent-soft)", borderColor: "var(--accent)", color: "var(--ink)" }}
        >
          {notice}
        </div>
      )}

      <form
        onSubmit={onSaveSelected}
        className="space-y-4 rounded-2xl border p-5 text-xs"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <input
            required
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="Base URL (mis. https://openrouter.ai/api/v1)"
            className="rounded-xl border px-3 py-2 font-mono outline-none focus:border-[var(--accent)]"
            style={{ background: "var(--bg)", borderColor: "var(--border)" }}
          />
          <div className="flex gap-2">
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder="API Key pribadimu (terenkripsi)"
              className="flex-1 rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
              style={{ background: "var(--bg)", borderColor: "var(--border)" }}
            />
            <button
              type="button"
              disabled={discovering}
              onClick={() => void onDiscover()}
              className="shrink-0 rounded-xl border px-3.5 py-2 font-medium transition hover:border-[var(--accent)]"
              style={{
                background: "var(--surface-muted)",
                borderColor: "var(--border)",
                color: "var(--accent)",
              }}
            >
              {discovering ? "Memuat..." : "Ambil daftar model"}
            </button>
          </div>
        </div>

        {discovered.length > 0 && (
          <div className="space-y-3 border-t pt-4" style={{ borderColor: "var(--border)" }}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="font-medium">
                Pilih satu atau beberapa model ({selectedIds.size} dipilih dari {discovered.length}):
              </p>
              <input
                value={groupName}
                onChange={(e) => setGroupName(e.target.value)}
                placeholder="Nama grup kustom (opsional, mis. Model DeepSeek)"
                className="w-72 rounded-xl border px-3 py-1.5 outline-none focus:border-[var(--accent)]"
                style={{ background: "var(--bg)", borderColor: "var(--border)" }}
              />
            </div>

            <div className="space-y-3">
              {Object.entries(groupedDiscovered).map(([grp, items]) => {
                const allIn = items.every((m) => selectedIds.has(m.id));
                return (
                  <div
                    key={grp}
                    className="space-y-2 rounded-xl border p-3"
                    style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold">
                        {grp}{" "}
                        <span className="font-normal" style={{ color: "var(--ink-muted)" }}>
                          ({items.length})
                        </span>
                      </span>
                      <button
                        type="button"
                        onClick={() => toggleGroup(items)}
                        className="text-[11px] font-medium hover:underline"
                        style={{ color: "var(--accent)" }}
                      >
                        {allIn ? "Batal pilih grup" : "Pilih semua grup"}
                      </button>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {items.map((item) => {
                        const active = selectedIds.has(item.id);
                        return (
                          <button
                            key={item.id}
                            type="button"
                            onClick={() => toggleOne(item.id)}
                            className="rounded-full border px-2.5 py-1 font-mono text-[11px] transition"
                            style={{
                              background: active ? "var(--accent-soft)" : "var(--surface)",
                              borderColor: active ? "var(--accent)" : "var(--border)",
                              color: active ? "var(--accent)" : "var(--ink)",
                            }}
                          >
                            {active ? "✓ " : ""}
                            {item.id}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={saving || selectedIds.size === 0}
                className="rounded-xl px-5 py-2 font-semibold transition hover:opacity-90 disabled:opacity-45"
                style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
              >
                {saving ? "Menyimpan..." : `Simpan ${selectedIds.size} Model Terpilih`}
              </button>
            </div>
          </div>
        )}
      </form>

      <section className="space-y-3 text-xs">
        <h2 className="text-sm font-semibold">Model Pribadi Kamu ({models.length} / 30)</h2>
        {models.length === 0 ? (
          <p className="rounded-2xl border p-5 text-center" style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}>
            Belum ada model pribadi. Masukkan Base URL + API Key kamu di atas lalu klik &ldquo;Ambil daftar model&rdquo;.
          </p>
        ) : (
          Object.entries(groupedSaved).map(([grp, items]) => (
            <div key={grp} className="space-y-2">
              <p className="px-1 font-semibold" style={{ color: "var(--ink-muted)" }}>
                {grp} ({items.length})
              </p>
              <ul className="space-y-2">
                {items.map((m) => (
                  <li
                    key={m.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border p-3.5"
                    style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                  >
                    <div>
                      <p className="text-sm font-semibold">
                        {m.display_name}{" "}
                        <span className="font-mono text-xs font-normal" style={{ color: "var(--ink-muted)" }}>
                          ({m.upstream_model_id})
                        </span>
                      </p>
                      <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
                        {m.base_url} · ctx {m.context_limit}
                        {m.supports_tools ? " · tools" : ""}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => void onToggleEnabled(m)}
                        className="rounded-lg border px-3 py-1 font-medium"
                        style={{
                          borderColor: "var(--border)",
                          color: m.enabled ? "var(--ink-muted)" : "var(--ok)",
                        }}
                      >
                        {m.enabled ? t.disable : t.enable}
                      </button>
                      <button
                        type="button"
                        onClick={() => void onDelete(m)}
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
            </div>
          ))
        )}
      </section>
    </main>
  );
}
