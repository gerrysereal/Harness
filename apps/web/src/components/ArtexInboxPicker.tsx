"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { InboxList, parseInboxList } from "@/lib/artex-preview";
import { Locale } from "@/lib/i18n";
import { formatUtcTimestamp } from "@/lib/usage";

const muted = { color: "var(--ink-muted)" };
const panel = { background: "var(--surface)", borderColor: "var(--border)" };

export function ArtexInboxPicker({ locale, busy, onLoad }: {
  locale: Locale;
  busy: boolean;
  onLoad: (project: string) => void;
}) {
  const id = locale === "id";
  const [list, setList] = useState<InboxList | null>(null);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const refresh = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(false);
    try {
      const value = parseInboxList(await apiFetch<unknown>("/admin/security/artex/inbox", {cache: "no-store", signal}));
      if (signal?.aborted) return;
      setList(value);
      setSelected(old => value.projects.some(p => p.project === old)
        ? old : value.projects[0]?.project ?? "");
    } catch {
      if (!signal?.aborted) { setList(null); setSelected(""); setError(true); }
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  const entry = list?.projects.find(p => p.project === selected);
  const stateLabel = (state: string) => state === "available" ? (id ? "Tersedia" : "Available")
    : state === "expired" ? (id ? "Kedaluwarsa" : "Expired") : (id ? "Menunggu" : "Waiting");
  return <div className="space-y-2">
    <div className="flex flex-wrap items-end gap-2">
      <label className="text-xs space-y-1">
        <span className="block">{id ? "Proyek inbox" : "Inbox project"}</span>
        <select className="rounded border p-2 max-w-full" style={panel} value={selected}
          disabled={busy || loading || !list?.projects.length} onChange={e => setSelected(e.target.value)}>
          {!list?.projects.length && <option value="">{id ? "Belum ada proyek" : "No projects"}</option>}
          {list?.projects.map(p => <option key={p.project} value={p.project}>
            {p.project} · {stateLabel(p.state)}
          </option>)}
        </select>
      </label>
      <button type="button" className="ui-button ui-secondary text-xs" disabled={busy || loading}
        onClick={() => void refresh()}>{id ? "Muat ulang inbox" : "Refresh inboxes"}</button>
      <button type="button" className="ui-button ui-secondary text-xs" disabled={busy || loading || !entry}
        onClick={() => { if (entry) onLoad(entry.project); }}>{id ? "Ambil preview ARTEX" : "Load ARTEX preview"}</button>
    </div>
    {entry && <p className="text-xs" style={muted}>{stateLabel(entry.state)} · {entry.count} {id ? "temuan" : "findings"}
      {" · "}{formatUtcTimestamp(entry.received_at ?? undefined, locale)}</p>}
    {list?.mode === "disabled" && <p className="text-xs" style={muted}>{id ? "Inbox tidak aktif untuk akun ini." : "Inbox disabled for this account."}</p>}
    {list?.mode === "registry" && list.projects.length === 0 && <p className="text-xs" style={muted}>{id
      ? "Daftarkan label di Project Registry, lalu muat ulang inbox." : "Register a label in Project Registry, then refresh inboxes."}</p>}
    {loading && <p role="status" className="text-xs" style={muted}>{id ? "Memuat daftar..." : "Loading inbox list..."}</p>}
    {error && <p role="alert" className="text-xs" style={muted}>{id ? "Daftar inbox tidak tersedia." : "Inbox list unavailable."}</p>}
  </div>;
}
