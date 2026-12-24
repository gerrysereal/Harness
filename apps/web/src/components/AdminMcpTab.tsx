"use client";

import { FormEvent, useState } from "react";

import { IconTrash } from "@/components/Icons";
import {
  AdminMcpServer,
  AdminModel,
  AdminOptimizerSettings,
  AdminRouterSettings,
} from "@/lib/admin";
import { apiFetch } from "@/lib/api";

interface Props {
  csrf: string;
  servers: AdminMcpServer[];
  optimizer: AdminOptimizerSettings;
  routerCfg: AdminRouterSettings;
  models: AdminModel[];
  onChanged: () => Promise<void>;
  onError: (msg: string | null) => void;
}

export function AdminMcpTab({
  csrf,
  servers,
  optimizer,
  routerCfg,
  models,
  onChanged,
  onError,
}: Props) {
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [allowedTools, setAllowedTools] = useState("");
  const [allowAll, setAllowAll] = useState(false);
  const [saving, setSaving] = useState(false);
  const [syncingId, setSyncingId] = useState<string | null>(null);
  const [fallbackDraft, setFallbackDraft] = useState(routerCfg.fallback_models.join(", "));

  async function onUpdateRouter(patch: Partial<AdminRouterSettings>) {
    onError(null);
    try {
      await apiFetch("/admin/router", {
        method: "PATCH",
        csrfToken: csrf,
        body: JSON.stringify(patch),
      });
      await onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Gagal update router");
    }
  }

  async function onUpdateOpt(patch: Partial<AdminOptimizerSettings>) {
    onError(null);
    try {
      await apiFetch("/admin/optimizer", {
        method: "PATCH",
        csrfToken: csrf,
        body: JSON.stringify(patch),
      });
      await onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Gagal update optimizer");
    }
  }

  async function onClearCache() {
    onError(null);
    await apiFetch("/admin/optimizer/clear-cache", { method: "POST", csrfToken: csrf });
    await onChanged();
  }

  async function onAddServer(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    onError(null);
    try {
      await apiFetch("/admin/mcp-servers", {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({
          name: name.trim(),
          base_url: baseUrl.trim(),
          api_key: apiKey.trim(),
          allow_all_users: allowAll,
          allowed_tools: allowedTools.trim(),
        }),
      });
      setName("");
      setBaseUrl("");
      setApiKey("");
      setAllowedTools("");
      await onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Gagal menambah MCP server");
    } finally {
      setSaving(false);
    }
  }

  async function onSync(id: string) {
    setSyncingId(id);
    onError(null);
    try {
      await apiFetch(`/admin/mcp-servers/${id}/sync`, { method: "POST", csrfToken: csrf });
      await onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Sinkronisasi MCP gagal");
    } finally {
      setSyncingId(null);
    }
  }

  async function onPatchServer(id: string, body: Record<string, unknown>) {
    await apiFetch(`/admin/mcp-servers/${id}`, {
      method: "PATCH",
      csrfToken: csrf,
      body: JSON.stringify(body),
    });
    await onChanged();
  }

  async function onDeleteServer(id: string) {
    await apiFetch(`/admin/mcp-servers/${id}`, { method: "DELETE", csrfToken: csrf });
    await onChanged();
  }

  return (
    <div className="space-y-6 text-xs">
      <section
        className="space-y-3 rounded-2xl border p-5"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div>
          <h2 className="text-sm font-semibold">Intelligent Model Router & Fallback Chain</h2>
          <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
            Saat user memilih <code>Auto (Smart Router)</code>, Harness otomatis memilih model terbaik
            per jenis tugas (&lt;1 ms, 0 token tambahan) dan beralih ke fallback jika upstream error.
          </p>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          {(
            [
              ["fast_model", "Fast (chat ringan / ringkasan)"],
              ["code_model", "Code (coding / debug / audit)"],
              ["reasoning_model", "Reasoning (arsitektur / analisis)"],
              ["vision_model", "Vision (analisis gambar / screenshot)"],
            ] as const
          ).map(([field, label]) => (
            <label key={field} className="space-y-1">
              <span className="block font-medium">{label}</span>
              <select
                value={routerCfg[field]}
                onChange={(e) => void onUpdateRouter({ [field]: e.target.value })}
                className="w-full rounded-xl border px-3 py-2 font-mono outline-none focus:border-[var(--accent)]"
                style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
              >
                <option value="">Otomatis (deteksi dari nama model)</option>
                {models
                  .filter((m) => m.enabled)
                  .map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.display_name} ({m.id})
                    </option>
                  ))}
              </select>
            </label>
          ))}
        </div>

        <div
          className="flex flex-wrap items-end gap-2 border-t pt-3"
          style={{ borderColor: "var(--border)" }}
        >
          <label className="min-w-60 flex-1 space-y-1">
            <span className="block font-medium">
              Fallback Chain (urutan model cadangan, pisahkan dengan koma)
            </span>
            <input
              value={fallbackDraft}
              onChange={(e) => setFallbackDraft(e.target.value)}
              placeholder="mis. glm-5.2, qwen3-coder:30b"
              className="w-full rounded-xl border px-3 py-1.5 font-mono outline-none focus:border-[var(--accent)]"
              style={{ background: "var(--bg)", borderColor: "var(--border)" }}
            />
          </label>
          <button
            type="button"
            onClick={() =>
              void onUpdateRouter({
                fallback_models: fallbackDraft
                  .split(",")
                  .map((s) => s.trim())
                  .filter(Boolean),
              })
            }
            className="rounded-xl px-4 py-2 font-semibold transition hover:opacity-90"
            style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
          >
            Simpan Fallback
          </button>
        </div>

        <div
          className="flex items-center justify-between border-t pt-3"
          style={{ borderColor: "var(--border)" }}
        >
          <span className="font-medium">
            Auto-Fallback Model Stabil (otomatis pilih backup sehat jika error/timeout meski chain kosong)
          </span>
          <button
            type="button"
            onClick={() => void onUpdateRouter({ auto_fallback: !(routerCfg.auto_fallback ?? true) })}
            className="rounded-lg border px-3 py-1 font-medium"
            style={{
              borderColor: "var(--border)",
              color: (routerCfg.auto_fallback ?? true) ? "var(--ok)" : "var(--ink-muted)",
            }}
          >
            {(routerCfg.auto_fallback ?? true) ? "ON" : "OFF"}
          </button>
        </div>

        <div
          className="flex items-center justify-between border-t pt-3"
          style={{ borderColor: "var(--border)" }}
        >
          <span className="font-medium">
            Auto-Pindah Saat Antrean Penuh (langsung alihkan ke model stabil idle jika antre)
          </span>
          <button
            type="button"
            onClick={() =>
              void onUpdateRouter({ queue_spillover: !(routerCfg.queue_spillover ?? true) })
            }
            className="rounded-lg border px-3 py-1 font-medium"
            style={{
              borderColor: "var(--border)",
              color: (routerCfg.queue_spillover ?? true) ? "var(--ok)" : "var(--ink-muted)",
            }}
          >
            {(routerCfg.queue_spillover ?? true) ? "ON" : "OFF"}
          </button>
        </div>

        {(routerCfg.health?.length ?? 0) > 0 && (
          <div className="space-y-1.5 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <span className="block font-medium">Status Stabilitas Model (Runtime)</span>
            <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
              {routerCfg.health?.map((h) => (
                <span
                  key={h.model_id}
                  className="rounded-full border px-2.5 py-0.5"
                  style={{
                    background: "var(--bg)",
                    borderColor: h.status === "healthy" ? "var(--border)" : "var(--danger)",
                    color: h.status === "healthy" ? "var(--ok)" : "var(--danger)",
                  }}
                  title={h.last_error || `${h.successes} sukses · ${h.failures} gagal`}
                >
                  {h.model_id}: {h.status === "healthy" ? `stabil (${h.avg_latency_ms}ms)` : `cooldown ${h.cooldown_remaining_sec}s`}
                </span>
              ))}
            </div>
          </div>
        )}
      </section>

      <section
        className="space-y-3 rounded-2xl border p-5"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold">Advanced 5-Layer Cache & Token Optimizer</h2>
            <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
              Exact Cache + Semantic Cache + Context Summary Cache + Provider KV-Cache Telemetry + Tool Result Cache.
              Aktif untuk chat web &amp; endpoint `/v1/chat/completions`.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void onClearCache()}
            className="rounded-lg border px-3 py-1.5 font-medium"
            style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}
          >
            Bersihkan Semua Cache
          </button>
        </div>

        <div className="grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
          {[
            ["Exact Cache Hits", `${optimizer.stats.hits} / ${optimizer.stats.hits + optimizer.stats.misses}`],
            ["Semantic Hits", `${optimizer.stats.semantic_hits ?? 0} (${optimizer.stats.semantic_entries ?? 0} entri)`],
            ["Tool Cache Hits", `${optimizer.stats.tool_cache_hits ?? 0} (${optimizer.stats.tool_cache_entries ?? 0} entri)`],
            ["Provider KV-Cache", `${(optimizer.stats.provider_cached_tokens ?? 0).toLocaleString()} tok`],
            [
              "Total Hemat",
              `${(optimizer.stats.tokens_saved_cache + optimizer.stats.tokens_saved_compression).toLocaleString()} tok`,
            ],
          ].map(([label, val]) => (
            <div
              key={label}
              className="rounded-xl border px-3 py-2"
              style={{ background: "var(--bg)", borderColor: "var(--border)" }}
            >
              <p className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
                {label}
              </p>
              <p className="mt-0.5 font-mono text-sm font-semibold">{val}</p>
            </div>
          ))}
        </div>

        <div
          className="flex items-center justify-between border-t pt-3"
          style={{ borderColor: "var(--border)" }}
        >
          <span className="font-medium">Kompresi Konteks &amp; Tool Output (buang ANSI/duplikat, jaga indentasi kode)</span>
          <button
            type="button"
            onClick={() => void onUpdateOpt({ compress_context: !optimizer.compress_context })}
            className="rounded-lg border px-3 py-1 font-medium"
            style={{
              borderColor: "var(--border)",
              color: optimizer.compress_context ? "var(--ok)" : "var(--ink-muted)",
            }}
          >
            {optimizer.compress_context ? "ON" : "OFF"}
          </button>
        </div>

        <div
          className="flex flex-wrap items-center justify-between gap-2 border-t pt-3"
          style={{ borderColor: "var(--border)" }}
        >
          <span className="font-medium">Exact Response Cache (LRU + TTL, 0 token untuk query identik)</span>
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-1.5" style={{ color: "var(--ink-muted)" }}>
              <span>TTL (dtk)</span>
              <input
                type="number"
                min={30}
                max={86400}
                defaultValue={optimizer.cache_ttl_sec}
                onBlur={(e) => {
                  const val = Number(e.target.value);
                  if (val >= 30 && val !== optimizer.cache_ttl_sec) {
                    void onUpdateOpt({ cache_ttl_sec: val });
                  }
                }}
                className="w-20 rounded-lg border px-2 py-1 font-mono"
                style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
              />
            </label>
            <button
              type="button"
              onClick={() => void onUpdateOpt({ response_cache: !optimizer.response_cache })}
              className="rounded-lg border px-3 py-1 font-medium"
              style={{
                borderColor: "var(--border)",
                color: optimizer.response_cache ? "var(--ok)" : "var(--ink-muted)",
              }}
            >
              {optimizer.response_cache ? "ON" : "OFF"}
            </button>
          </div>
        </div>

        <div
          className="flex items-center justify-between border-t pt-3"
          style={{ borderColor: "var(--border)" }}
        >
          <span className="font-medium">Semantic Cache Ringan (cosine TF-IDF + trigram untuk pertanyaan mirip)</span>
          <button
            type="button"
            onClick={() => void onUpdateOpt({ semantic_cache: !optimizer.semantic_cache })}
            className="rounded-lg border px-3 py-1 font-medium"
            style={{
              borderColor: "var(--border)",
              color: optimizer.semantic_cache ? "var(--ok)" : "var(--ink-muted)",
            }}
          >
            {optimizer.semantic_cache ? "ON" : "OFF"}
          </button>
        </div>

        <div
          className="flex items-center justify-between border-t pt-3"
          style={{ borderColor: "var(--border)" }}
        >
          <span className="font-medium">Tool Result Cache (cache hasil MCP read-only seperti audit TLS/schema)</span>
          <button
            type="button"
            onClick={() => void onUpdateOpt({ tool_cache: !optimizer.tool_cache })}
            className="rounded-lg border px-3 py-1 font-medium"
            style={{
              borderColor: "var(--border)",
              color: optimizer.tool_cache ? "var(--ok)" : "var(--ink-muted)",
            }}
          >
            {optimizer.tool_cache ? "ON" : "OFF"}
          </button>
        </div>
      </section>

      <section className="space-y-4">
        <form
          onSubmit={onAddServer}
          className="grid gap-3 rounded-2xl border p-5 sm:grid-cols-2"
          style={{ background: "var(--surface)", borderColor: "var(--border)" }}
        >
          <div className="sm:col-span-2">
            <h2 className="text-sm font-semibold">Remote MCP Servers (Streamable HTTP)</h2>
            <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
              Hubungkan AgentWorkbench MCP Hub (mis. `https://mcp.conduplex.my.id/devsecops-sandbox/mcp`)
              atau server MCP Streamable HTTP lainnya.
            </p>
          </div>
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Nama server (mis. devsecops-sandbox)"
            className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
            style={{ background: "var(--bg)", borderColor: "var(--border)" }}
          />
          <input
            required
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="URL MCP (https://mcp.domain.com/devsecops-sandbox/mcp)"
            className="rounded-xl border px-3 py-2 font-mono outline-none focus:border-[var(--accent)]"
            style={{ background: "var(--bg)", borderColor: "var(--border)" }}
          />
          <input
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder="Bearer Token / MCP_AUTH_TOKEN (terenkripsi)"
            className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
            style={{ background: "var(--bg)", borderColor: "var(--border)" }}
          />
          <input
            value={allowedTools}
            onChange={(e) => setAllowedTools(e.target.value)}
            placeholder="Filter nama tool (opsional, pisah koma)"
            className="rounded-xl border px-3 py-2 font-mono outline-none focus:border-[var(--accent)]"
            style={{ background: "var(--bg)", borderColor: "var(--border)" }}
          />
          <div className="flex items-center justify-between gap-3 sm:col-span-2">
            <label className="flex cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                checked={allowAll}
                onChange={(e) => setAllowAll(e.target.checked)}
              />
              <span>Izinkan semua user memakai tool MCP ini</span>
            </label>
            <button
              type="submit"
              disabled={saving}
              className="rounded-xl px-5 py-2 font-semibold transition hover:opacity-90 disabled:opacity-50"
              style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
            >
              {saving ? "Menyimpan..." : "Tambah & Sinkron"}
            </button>
          </div>
        </form>

        <ul className="space-y-2.5">
          {servers.map((srv) => (
            <li
              key={srv.id}
              className="space-y-2 rounded-2xl border p-4"
              style={{ background: "var(--surface)", borderColor: "var(--border)" }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-sm font-semibold">
                    {srv.name}{" "}
                    <span
                      className="rounded-full px-2 py-0.5 text-[10px] font-medium"
                      style={{ background: "var(--surface-muted)", color: "var(--ink-muted)" }}
                    >
                      {srv.allow_all_users ? "Semua User" : "Admin Saja"}
                    </span>
                  </p>
                  <p className="mt-0.5 font-mono text-[11px]" style={{ color: "var(--ink-muted)" }}>
                    {srv.base_url} · {srv.tool_count} tool
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={syncingId === srv.id}
                    onClick={() => void onSync(srv.id)}
                    className="rounded-lg border px-2.5 py-1 font-medium"
                    style={{ borderColor: "var(--border)", color: "var(--accent)" }}
                  >
                    {syncingId === srv.id ? "Sinkron..." : "Sinkron Tools"}
                  </button>
                  <button
                    type="button"
                    onClick={() => void onPatchServer(srv.id, { allow_all_users: !srv.allow_all_users })}
                    className="rounded-lg border px-2.5 py-1 font-medium"
                    style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}
                  >
                    {srv.allow_all_users ? "Set Admin Saja" : "Buka Semua User"}
                  </button>
                  <button
                    type="button"
                    onClick={() => void onPatchServer(srv.id, { enabled: !srv.enabled })}
                    className="rounded-lg border px-2.5 py-1 font-medium"
                    style={{
                      borderColor: "var(--border)",
                      color: srv.enabled ? "var(--ink-muted)" : "var(--ok)",
                    }}
                  >
                    {srv.enabled ? "Nonaktifkan" : "Aktifkan"}
                  </button>
                  <button
                    type="button"
                    onClick={() => void onDeleteServer(srv.id)}
                    aria-label="Hapus MCP server"
                    className="rounded-lg p-1.5 transition hover:bg-[var(--danger-soft)]"
                    style={{ color: "var(--danger)" }}
                  >
                    <IconTrash className="h-4 w-4" />
                  </button>
                </div>
              </div>
              {srv.last_error && (
                <p className="text-[11px]" style={{ color: "var(--danger)" }}>
                  Error terakhir: {srv.last_error}
                </p>
              )}
              {srv.tool_names.length > 0 && (
                <div className="flex flex-wrap gap-1">
                  {srv.tool_names.map((tn) => (
                    <span
                      key={tn}
                      className="rounded-md border px-2 py-0.5 font-mono text-[10px]"
                      style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                    >
                      {tn}
                    </span>
                  ))}
                </div>
              )}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
