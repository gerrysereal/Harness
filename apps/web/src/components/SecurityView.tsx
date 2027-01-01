"use client";

import Link from "next/link";
import { StoredSecurityPanel } from "@/components/StoredSecurityPanel";
import { ArtexInboxPicker } from "@/components/ArtexInboxPicker";
import { ArtexProjectRegistry } from "@/components/ArtexProjectRegistry";
import { ArtexStatusPanel } from "@/components/ArtexStatusPanel";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch, AuthResponse } from "@/lib/api";
import { parseArtexInbox, requireInboxProject } from "@/lib/artex-preview";
import { Locale, getMessages } from "@/lib/i18n";
import { applyTheme, readInitialTheme } from "@/lib/theme";
import { formatUtcTimestamp } from "@/lib/usage";
import {
  findingKey, mergeSecurityFindings, readSecurityPreview, SecurityFinding, SEVERITIES,
} from "@/lib/security-preview";

const panel = { background: "var(--surface)", borderColor: "var(--border)" };
const muted = { color: "var(--ink-muted)" };
const accent = { color: "var(--accent)" };

export function SecurityFindings({ findings, locale }: { findings: SecurityFinding[]; locale: Locale }) {
  const id = locale === "id";
  return <>
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
      {SEVERITIES.map(severity => <section key={severity} className="rounded-lg border p-3" style={panel}>
        <p className="text-xs capitalize" style={muted}>{severity}</p>
        <p className="mt-1 font-mono text-lg font-semibold">{findings.filter(f => f.severity === severity).length}</p>
      </section>)}
    </div>
    {findings.length === 0 ? <p className="rounded-lg border p-4 text-sm" style={panel}>
      {id ? "Belum ada metadata yang diimpor. Ini bukan bukti tidak ada kerentanan." : "No metadata imported. This is not evidence of no vulnerabilities."}
    </p> : <div className="space-y-3">
      {findings.map(f => <article key={findingKey(f)} className="rounded-lg border p-4 space-y-2" style={panel}>
        <div className="flex flex-wrap gap-2 text-xs">
          <span className="border rounded px-2 py-1 capitalize" style={{ borderColor: "var(--border)" }}>{f.severity}</span>
          <span className="border rounded px-2 py-1" style={{ borderColor: "var(--border)", ...muted }}>
            {f.provenance === "synthetic" ? (id ? "SINTETIS · DEMO" : "SYNTHETIC · DEMO") : (id ? "Ditinjau operator (klaim)" : "Operator-reviewed (claimed)")}
          </span>
          <span style={muted}>{id ? "Belum diverifikasi Harness" : "Not verified by Harness"}</span>
        </div>
        <h2 className="font-medium break-words">{f.title}</h2>
        <dl className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs break-all">
          {[[id ? "Proyek" : "Project", f.project], [id ? "Instans sumber" : "Source instance", f.source_instance],
            ["Finding ID", f.finding_id], [id ? "Diamati (UTC)" : "Observed (UTC)", formatUtcTimestamp(f.observed_at_utc, locale)]].map(([label, value]) =>
              <div key={label}><dt style={muted}>{label}</dt><dd className="font-mono">{value}</dd></div>
            )}
        </dl>
        <p className="text-sm break-words">{f.summary}</p>
        <h3 className="text-xs font-medium" style={muted}>{id ? "Saran perbaikan (dari file)" : "Remediation (from file)"}</h3>
        <p className="text-sm break-words">{f.remediation}</p>
      </article>)}
    </div>}
  </>;
}

export function SecurityView() {
  const [locale, setLocale] = useState<Locale>("id");
  const [auth, setAuth] = useState<"loading" | "allowed" | "denied">("loading");
  const [csrf, setCsrf] = useState("");
  const [findings, setFindings] = useState<SecurityFinding[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [notice, setNotice] = useState(false);
  const [reviewed, setReviewed] = useState(false);
  const [inboxNotice, setInboxNotice] = useState<"disabled" | "waiting" | "expired" | "loaded" | "error" | null>(null);
  const generation = useRef(0);
  const invalidate = useCallback(() => { generation.current++; }, []);
  const id = locale === "id";
  const t = getMessages(locale);

  useEffect(() => {
    applyTheme(readInitialTheme());
    const controller = new AbortController();
    apiFetch<AuthResponse>("/auth/me", { cache: "no-store", signal: controller.signal })
      .then(me => {
        if (controller.signal.aborted) return;
        setLocale(me.user.locale);
        setCsrf(me.csrf_token);
        setAuth(me.user.role === "admin" ? "allowed" : "denied");
      })
      .catch(() => { if (!controller.signal.aborted) setAuth("denied"); });
    return () => { controller.abort(); invalidate(); };
  }, [invalidate]);

  if (auth === "loading") return <main className="p-6 text-sm">{t.loading}</main>;
  if (auth !== "allowed") return <main className="mx-auto max-w-3xl p-6 space-y-3 text-sm">
    <p>{id ? "Security Workspace tersedia untuk administrator." : "Security Workspace is available to administrators."}</p>
    <Link href="/" className="underline" style={accent}>{t.backToChat}</Link>
  </main>;

  const importFile = async (file: File | undefined) => {
    if (!file || busy || !reviewed) return;
    const current = ++generation.current;
    setBusy(true);
    setError(false);
    setNotice(false);
    try {
      const parsed = await readSecurityPreview(file);
      if (current !== generation.current) return;
      const merged = mergeSecurityFindings(findings, parsed);
      setFindings(merged);
      setNotice(true);
    } catch {
      if (current === generation.current) setError(true);
    } finally {
      if (current === generation.current) setBusy(false);
    }
  };
  const loadArtexPreview = async (project: string) => {
    if (busy) return;
    const current = ++generation.current;
    setBusy(true);
    setInboxNotice(null);
    try {
      const inbox = parseArtexInbox(await apiFetch<unknown>("/admin/security/artex/preview?project=" + encodeURIComponent(project), { cache: "no-store" }));
      if (current !== generation.current) return;
      if (inbox.state === "disabled" || inbox.state === "waiting" || inbox.state === "expired") {
        setInboxNotice(inbox.state);
        return;
      }
      if (inbox.state !== "available") throw new Error("Invalid inbox");
      setFindings(mergeSecurityFindings(findings, requireInboxProject(inbox.findings, project)));
      setReviewed(false);
      setNotice(false);
      setError(false);
      setInboxNotice("loaded");
    } catch {
      if (current === generation.current) setInboxNotice("error");
    } finally {
      if (current === generation.current) setBusy(false);
    }
  };
  const clear = () => {
    generation.current++;
    setFindings([]);
    setError(false);
    setNotice(false);
    setBusy(false);
    setReviewed(false);
    setInboxNotice(null);
  };

  return <main className="mx-auto max-w-4xl px-5 py-8 space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-3 border-b pb-4" style={{ borderColor: "var(--border)" }}>
      <div><h1 className="text-lg font-semibold">Security Workspace</h1><p className="text-xs mt-1" style={muted}>
        {id ? "Tahap 4 · Preview, penyimpanan, dan analisis metadata" : "Phase 4 · Metadata preview, storage, and analysis"}
      </p></div>
      <Link href="/" className="underline text-xs" style={accent}>{t.backToChat}</Link>
    </header>
    <ArtexStatusPanel locale={locale} />
    <ArtexProjectRegistry locale={locale} csrf={csrf} />
    <section className="rounded-lg border p-4 space-y-3 text-sm" style={panel}>
      <h2 className="font-semibold">{id ? "Inbox metadata ARTEX" : "ARTEX metadata inbox"}</h2>
      <p className="text-xs" style={muted}>{id
        ? "Pilih proyek dan ambil batch metadata yang dikirim operator dari VPS. Preview sementara di memori, dapat diambil selama 15 menit dan bisa hilang saat restart; bukan verifikasi temuan atau pemanggilan tool."
        : "Select a project and load the metadata batch sent by the VPS operator. The in-memory inbox is readable for 15 minutes and may disappear on restart; no verification or tool calls."}</p>
      <ArtexInboxPicker locale={locale} busy={busy} onLoad={project => void loadArtexPreview(project)} />
      {inboxNotice && <p role={inboxNotice === "error" ? "alert" : "status"} className="text-xs" style={muted}>
        {inboxNotice === "loaded" ? (id ? "Preview dimuat. Tinjau sebelum menyimpan; duplikat identik diabaikan." : "Preview loaded. Review before saving; identical duplicates ignored.")
          : inboxNotice === "disabled" ? (id ? "Inbox belum diaktifkan untuk akun ini." : "Inbox is not enabled for this account.")
          : inboxNotice === "waiting" ? (id ? "Menunggu metadata dari VPS." : "Waiting for metadata from VPS.")
          : inboxNotice === "expired" ? (id ? "Preview kedaluwarsa. Kirim ulang metadata yang ditinjau." : "Preview expired. Resend reviewed metadata.")
          : (id ? "Preview tidak dapat dimuat atau identitas konflik. Preview sebelumnya tidak berubah." : "Preview unavailable or conflicting identity. Existing preview unchanged.")}
      </p>}
    </section>
    <section className="rounded-lg border p-4 space-y-3 text-sm" style={panel}>
      <p>{id ? "Impor JSON yang sudah disanitasi dan dinormalisasi ke format Harness. Bukan ekspor ARTEX mentah." : "Import sanitized JSON normalized to the Harness format. Not a raw ARTEX export."}</p>
      <p className="text-xs" style={muted}>{id ? "Impor hanya membuat preview lokal. Metadata yang ditinjau dapat disimpan secara eksplisit di panel penyimpanan. Impor tidak memanggil AI atau melakukan pemindaian. Severity dan saran berasal dari file; bukan validasi keamanan." : "Import only creates a local preview. Reviewed metadata can be explicitly saved in the storage panel. Import does not scan or call AI. Severity and advice come from the file; not security validation."}</p>
      <label className="flex gap-2 items-start text-xs">
        <input type="checkbox" checked={reviewed} disabled={busy} onChange={e => setReviewed(e.target.checked)} className="mt-0.5" />
        <span>{id ? "Saya sudah memeriksa metadata: tanpa rahasia, data pribadi, atau HTTP mentah; aset dalam lingkup izin, atau data sintetis." : "I reviewed metadata: no secrets, personal data, or raw HTTP; authorized assets or synthetic data."}</span>
      </label>
      <div className="flex flex-wrap gap-3 items-center">
        <label className="block min-w-0 text-xs space-y-1">
          <span className="block font-medium">{id ? "Impor metadata (JSON)" : "Import metadata (JSON)"}</span>
          <input type="file" accept=".json,application/json" disabled={!reviewed || busy}
            onChange={e => { void importFile(e.target.files?.[0]); e.target.value = ""; }} className="max-w-full disabled:opacity-50" />
        </label>
        <button type="button" className="ui-button ui-secondary text-xs" onClick={clear} disabled={!busy && !findings.length && !error}>
          {id ? "Bersihkan preview" : "Clear preview"}
        </button>
      </div>
      <p className="text-xs" style={muted}>64 KiB / file · 100 {id ? "temuan maksimum per sesi" : "findings maximum per session"}</p>
      {busy && <p role="status" className="text-xs">{t.loading}</p>}
      {notice && <p role="status" className="text-xs" style={muted}>{id ? "Metadata diimpor. Duplikat identik tidak ditambahkan." : "Metadata imported. Identical duplicates not added."}</p>}
      {error && <p role="alert" className="text-xs" style={{ color: "var(--danger)" }}>{id ? "Impor ditolak: format, ukuran, batas jumlah, atau identitas bertentangan. Preview lama tidak diubah." : "Import rejected: invalid format, size, count, or conflicting identity. Prior preview is unchanged."}</p>}
    </section>
    <p className="text-sm font-medium">{findings.length} {id ? "temuan dalam preview" : "findings in preview"}</p>
    <p className="text-xs" style={muted}>{id ? "Riwayat QA tidak otomatis mengubah status temuan security." : "QA history does not automatically change security finding status."}</p>
    <SecurityFindings findings={findings} locale={locale} />
    <StoredSecurityPanel findings={findings} locale={locale} csrf={csrf} />
  </main>;
}
