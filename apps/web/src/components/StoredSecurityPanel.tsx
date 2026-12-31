"use client";

import { useEffect, useState } from "react";
import { FindingAnalysisPanel } from "@/components/FindingAnalysisPanel";
import { ApiError } from "@/lib/api";
import { Locale } from "@/lib/i18n";
import { findingKey, SecurityFinding } from "@/lib/security-preview";
import {
  canSavePreview, FindingCollection, loadFindingCollection, removeStoredFinding, saveFindingCollection,
} from "@/lib/security-storage";
import { formatUtcTimestamp } from "@/lib/usage";

const panel = { background: "var(--surface)", borderColor: "var(--border)" };
const muted = { color: "var(--ink-muted)" };

export function StoredSecurityPanel({
  findings, locale, csrf,
}: { findings: SecurityFinding[]; locale: Locale; csrf: string }) {
  const [stored, setStored] = useState<FindingCollection | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(true);
  const [consentedFindings, setConsentedFindings] = useState<SecurityFinding[] | null>(null);
  const consent = consentedFindings === findings;
  const [error, setError] = useState<number | null>(null);
  const [notice, setNotice] = useState(false);
  const id = locale === "id";

  useEffect(() => { setConsentedFindings(null); }, [findings]);
  useEffect(() => {
    const controller = new AbortController();
    setBusy(true);
    setError(null);
    setNotice(false);
    loadFindingCollection(controller.signal)
      .then(value => { if (!controller.signal.aborted) setStored(value); })
      .catch(e => { if (!controller.signal.aborted) { setStored(null); setError(e instanceof ApiError ? e.status : 0); } })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [refresh]);

  async function mutate(action: () => Promise<FindingCollection>) {
    if (busy || !stored) return;
    setBusy(true);
    setNotice(false);
    setError(null);
    try {
      setStored(await action());
      setNotice(true);
    } catch (e) {
      if (e instanceof ApiError && (e.status === 401 || e.status === 403)) setStored(null);
      setError(e instanceof ApiError ? e.status : 0);
    } finally {
      setBusy(false);
      setConsentedFindings(null);
    }
  }

  const canSave = canSavePreview(findings);
  const refreshRequired = error === 409;
  return <section className="rounded-lg border p-4 space-y-3 text-sm" style={panel}>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h2 className="font-semibold">{id ? "Temuan tersimpan · akun ini" : "Saved findings · this account"}</h2>
        <p className="text-xs mt-1" style={muted}>{id ? "Metadata yang ditinjau operator, bukan temuan terverifikasi." : "Operator-reviewed metadata, not verified findings."}</p>
      </div>
      <button type="button" className="ui-button ui-secondary text-xs" disabled={busy}
        onClick={() => setRefresh(v => v + 1)}>{id ? "Muat ulang" : "Refresh"}</button>
    </div>
    <p className="text-xs" style={muted}>{id
      ? "Simpan secara eksplisit ke database Harness. Maks 100 temuan / 64 KiB per akun. Demo sintetis tidak bisa disimpan. Penyimpanan sendiri tidak memanggil ARTEX, AI, atau melakukan pemindaian."
      : "Explicit save to the Harness database. Max 100 findings / 64 KiB per account. Synthetic demos cannot be saved. Saving itself does not scan, dispatch to ARTEX, or call AI."}</p>
    <label className="flex items-start gap-2 text-xs">
      <input type="checkbox" checked={consent} disabled={busy || !canSave || !stored || refreshRequired}
        onChange={e => setConsentedFindings(e.target.checked ? findings : null)} className="mt-0.5" />
      <span>{id ? "Saya mengizinkan menyimpan metadata temuan yang sudah disanitasi dan ditinjau, untuk aset yang diizinkan, tanpa rahasia atau data pribadi." : "I authorize storing sanitized, reviewed metadata for authorized assets, without secrets or personal data."}</span>
    </label>
    <button type="button" className="ui-button ui-secondary text-xs" disabled={busy || !consent || !canSave || !stored || refreshRequired}
      onClick={() => { if (stored) void mutate(() => saveFindingCollection(findings, stored.revision, csrf)); }}>
      {id ? "Simpan preview ke database" : "Save preview to database"}
    </button>
    {busy && <p role="status" className="text-xs" style={muted}>{id ? "Memuat..." : "Loading..."}</p>}
    {notice && <p role="status" className="text-xs" style={muted}>{id ? "Penyimpanan diperbarui." : "Storage updated."}</p>}
    {error !== null && <p role="alert" className="text-xs" style={{ color: "var(--danger)" }}>
      {error === 409 ? (id ? "Konflik identitas, kapasitas, atau revisi. Muat ulang dan tinjau sebelum mencoba lagi." : "Identity, capacity, or revision conflict. Refresh and review before retrying.")
        : error === 413 ? (id ? "Metadata terlalu besar. Kurangi jumlah temuan." : "Metadata too large. Reduce findings.")
          : (id ? "Tidak dapat mengakses penyimpanan. Muat ulang dan cek sesi." : "Storage unavailable. Refresh and check your session.")}
    </p>}
    {stored && <>
      <p className="font-mono text-xs">{stored.findings.length}/100 · {id ? "pembaruan terakhir" : "last update"}: {formatUtcTimestamp(stored.updated_at ?? undefined, locale)}</p>
      {stored.findings.length === 0 ? <p className="text-xs" style={muted}>{id ? "Belum ada metadata tersimpan. Ini bukan bukti tidak ada kerentanan." : "No saved metadata. This is not evidence of no vulnerabilities."}</p> :
        <div className="space-y-2">
          {stored.findings.map(f => <article key={findingKey(f)} className="rounded-md border p-3 space-y-2" style={{ borderColor: "var(--border)" }}>
            <div className="flex justify-between items-start gap-2">
              <div className="min-w-0">
                <p className="text-xs capitalize" style={muted}>{f.severity} · {id ? "ditinjau operator (klaim)" : "operator-reviewed (claimed)"}</p>
                <h3 className="font-medium break-words">{f.title}</h3>
              </div>
              <button type="button" className="ui-button ui-secondary text-xs shrink-0" disabled={busy || refreshRequired}
                onClick={() => {
                  if (window.confirm(id ? "Hapus metadata temuan ini dari database Harness?" : "Remove this finding metadata from the Harness database?")) {
                    void mutate(() => removeStoredFinding(f, stored.revision, csrf));
                  }
                }}>{id ? "Hapus" : "Remove"}</button>
            </div>
            <p className="text-xs font-mono break-all" style={muted}>{f.project} / {f.source_instance} / {f.finding_id}</p>
            <p className="text-xs" style={muted}>{formatUtcTimestamp(f.observed_at_utc, locale)} · {id ? "belum diverifikasi Harness" : "not verified by Harness"}</p>
            <p className="text-sm break-words">{f.summary}</p>
            <p className="text-xs break-words" style={muted}>{f.remediation}</p>
          </article>)}
        </div>}
    </>}
    {stored && <FindingAnalysisPanel key={stored.revision} findings={stored.findings} revision={stored.revision} locale={locale} csrf={csrf} />}
  </section>;
}
