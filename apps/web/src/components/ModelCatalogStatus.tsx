"use client";

import { useState } from "react";
import { apiFetch } from "@/lib/api";
import type { ModelPublic } from "@/lib/chat";
import type { Locale } from "@/lib/i18n";

export function catalogStatus(models: ModelPublic[] | null, value: string): "unknown" | "available" | "unavailable" {
  const wanted = value;
  if (!models || !wanted.trim()) return "unknown";
  return models.some((model) => model.id === wanted) ? "available" : "unavailable";
}

export function ModelCatalogStatus({ locale }: { locale: Locale }) {
  const id = locale === "id";
  const [models, setModels] = useState<ModelPublic[] | null>(null);
  const [value, setValue] = useState("");
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const status = catalogStatus(models, value);
  async function refresh() {
    setLoading(true);
    setFailed(false);
    setModels(null);
    try {
      setModels(await apiFetch<ModelPublic[]>("/models", { cache: "no-store" }));
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }
  return (
    <section className="space-y-3 rounded-[var(--radius-md)] border p-4" style={{ background: "var(--surface)", borderColor: "var(--border)" }}>
      <h2 className="text-sm font-semibold">{id ? "Cek status katalog lokal" : "Check local catalog status"}</h2>
      <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
        {id ? "Periksa ID model persis pada katalog aktif akun ini. Ini tidak memverifikasi kesehatan provider, kuota, API key provider, atau dukungan fitur." : "Check an exact model ID against this account's enabled catalog. This does not validate provider health, quota, credentials, or feature support."}
      </p>
      <div className="flex flex-wrap gap-2">
        <input value={value} maxLength={120} onChange={(e) => setValue(e.target.value)} aria-label={id ? "ID model" : "Model ID"} placeholder={id ? "ID model dari konfigurasi" : "Model ID from configuration"} className="min-w-[12rem] flex-1 rounded border px-3 py-2 text-sm" style={{ background: "var(--bg)", borderColor: "var(--border)" }} />
        <button type="button" className="ui-button ui-secondary" disabled={loading} onClick={() => void refresh()}>{loading ? (id ? "Memuat…" : "Loading…") : (id ? "Cek katalog" : "Check catalog")}</button>
      </div>
      <p role="status" className="text-xs">
        {failed ? (id ? "Katalog gagal dimuat; status belum diketahui." : "Could not load catalog; status unknown.") :
          status === "available" ? (id ? "Tersedia di katalog lokal." : "Available in local catalog.") :
          status === "unavailable" ? (id ? "Tidak tersedia di katalog lokal." : "Not available in local catalog.") :
          (id ? "Status belum diketahui." : "Status unknown.")}
      </p>
    </section>
  );
}
