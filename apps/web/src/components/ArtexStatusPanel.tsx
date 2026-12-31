"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import type { Locale } from "@/lib/i18n";
import { formatUtcTimestamp } from "@/lib/usage";

export interface ArtexStatus {
  state: "disabled" | "waiting" | "healthy" | "unavailable" | "stale";
  received_at: string | null;
  stale_after_seconds: number;
}

export function ArtexStatusSummary({ status, locale }: { status: ArtexStatus; locale: Locale }) {
  const id = locale === "id";
  const labels = {
    disabled: id ? "Belum dikonfigurasi untuk akun ini" : "Not configured for this account",
    waiting: id ? "Menunggu laporan pertama" : "Waiting for first heartbeat",
    healthy: id ? "Health dilaporkan OK" : "Health reported OK",
    unavailable: id ? "Health dilaporkan tidak tersedia" : "Health reported unavailable",
    stale: id ? "Laporan kedaluwarsa" : "Heartbeat stale",
  };
  return <>
    <p className="font-medium text-sm">{labels[status.state]}</p>
    <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
      {id ? "Terakhir diterima" : "Last received"}: {formatUtcTimestamp(status.received_at ?? undefined, locale)}
      {" · "}{id ? "Batas kesegaran" : "Freshness limit"}: {status.stale_after_seconds} s
    </p>
    <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
      {id
        ? "Status dikirim oleh connector dan hanya tentang endpoint health lokal; bukan bukti runner, model, tool, atau pengujian bekerja. Laporan disimpan di memori server dan dapat hilang saat restart."
        : "Status is connector-reported and covers only the local health endpoint; it does not verify runners, models, tools, or assessment results. Receipts are process-local and may disappear on restart."}
    </p>
  </>;
}

export function ArtexStatusPanel({ locale }: { locale: Locale }) {
  const id = locale === "id";
  const [status, setStatus] = useState<ArtexStatus | null>(null);
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(true);
  const [lastRefresh, setLastRefresh] = useState<string | undefined>();
  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(false);
    setStatus(null);
    try {
      const result = await apiFetch<ArtexStatus>("/admin/security/artex/status", {
        cache: "no-store", signal,
      });
      if (!signal?.aborted) {
        setStatus(result);
        setLastRefresh(new Date().toISOString());
      }
    } catch {
      if (!signal?.aborted) setError(true);
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);
  useEffect(() => {
    const c = new AbortController();
    void load(c.signal);
    return () => c.abort();
  }, [load]);
  return (
    <section className="rounded-lg border p-4 space-y-2" style={{ background: "var(--surface)", borderColor: "var(--border)" }}>
      <div className="flex flex-wrap gap-2 justify-between items-center">
        <h2 className="text-sm font-semibold">ARTEX Connector · {id ? "Status engine" : "Engine status"}</h2>
        <button className="ui-button ui-secondary text-xs" type="button" disabled={loading} onClick={() => void load()}>
          {id ? "Refresh status" : "Refresh status"}
        </button>
      </div>
      {loading ? <p role="status" className="text-xs">{id ? "Memuat status…" : "Loading status…"}</p> :
        error ? <p role="alert" className="text-xs" style={{ color: "var(--danger)" }}>{id ? "Status tidak dapat dibaca; kondisi engine belum diketahui." : "Could not read status; engine health unknown."}</p> :
          status && <ArtexStatusSummary status={status} locale={locale} />}
      {status && <p className="text-xs" style={{ color: "var(--ink-muted)" }}>{id ? "Snapshot ketika refresh" : "Snapshot at refresh"}: {formatUtcTimestamp(lastRefresh, locale)}</p>}
    </section>
  );
}
