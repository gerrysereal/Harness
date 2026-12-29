"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { apiFetch, AuthResponse } from "@/lib/api";
import { Locale, getMessages } from "@/lib/i18n";
import { applyTheme, readInitialTheme } from "@/lib/theme";
import { formatUtcTimestamp } from "@/lib/usage";
import { QaRunnerPanel } from "./QaRunnerPanel";
import {
  artifactUrl, fetchQaRun, MAX_EVIDENCE_BYTES, parseQaEvidence, QA_REPOSITORY,
  QaEvidence, QaRun, QaScope, runUrl,
} from "@/lib/qa";

const scopes = ["api", "web"] as const;
const panel = { background: "var(--surface)", borderColor: "var(--border)" };
const muted = { color: "var(--ink-muted)" };
const accent = { color: "var(--accent)" };

function resultColor(value: string) {
  return { color: value === "success" || value === "passed" ? "var(--ok)"
    : value === "failure" || value === "failed" ? "var(--danger)" : "var(--ink-muted)" };
}

export function QaEvidenceDetails({ report, locale }: { report: QaEvidence; locale: Locale }) {
  const id = locale === "id";
  return (
    <div className="mt-4 space-y-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
      <p className="text-xs" style={muted}>
        {id ? "JSON impor lokal · kecocokan run/revisi diperiksa, keaslian dan attempt tidak diverifikasi."
          : "Locally imported JSON · run/revision matched, authenticity and attempt not verified."}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm font-medium">{report.status}</span>
        <span className="text-xs" style={muted}>{formatUtcTimestamp(report.generatedAt, locale)}</span>
      </div>
      {report.counts && <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {Object.entries(report.counts).map(([key, count]) => (
          <div key={key} className="rounded-md border p-2" style={{ borderColor: "var(--border)" }}>
            <p className="text-xs capitalize" style={muted}>{key}</p>
            <p className="font-mono font-semibold">{count.toLocaleString(locale)}</p>
          </div>
        ))}
      </div>}
      <dl className="flex flex-wrap gap-2 text-xs">
        {Object.entries(report.checks).map(([key, value]) => (
          <div key={key} className="rounded border px-2 py-1" style={{ borderColor: "var(--border)" }}>
            <dt className="inline" style={muted}>{key}: </dt><dd className="inline">{value}</dd>
          </div>
        ))}
      </dl>
      {report.scenarios && <>
        <h3 className="text-sm font-medium">Compact benchmark</h3>
        <p className="text-xs" style={muted}>{id ? "Estimasi input lokal sintetis · 0 panggilan provider. Bukan tagihan atau kualitas model."
          : "Synthetic local input estimates · 0 provider calls. Not billing or model quality."}</p>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[540px] text-left text-xs">
            <thead style={muted}><tr>
              {["Scenario", "Req/profile", "Standard", "Compact", "Saved", "%"].map((h) => <th key={h} className="p-2 font-medium">{h}</th>)}
            </tr></thead>
            <tbody>
              {report.scenarios.map((s) => <tr key={s.name} className="border-t" style={{ borderColor: "var(--border)" }}>
                <td className="p-2 font-mono">{s.name}</td>
                {[s.requests, s.standard, s.compact, s.saved, s.percent.toFixed(2) + "%"].map((v, i) => <td key={i} className="p-2 font-mono">{v}</td>)}
              </tr>)}
            </tbody>
          </table>
        </div>
      </>}
    </div>
  );
}

export function QaRunSummary({
  run, reports, locale,
}: {
  run: QaRun; reports: Partial<Record<QaScope, QaEvidence>>; locale: Locale;
}) {
  const id = locale === "id";
  return (
    <div className="space-y-4">
      <section className="rounded-lg border p-4 space-y-2" style={panel}>
        <div className="flex flex-wrap justify-between gap-2 items-center">
          <h2 className="font-medium text-sm">{id ? "CI terbaru · push main" : "Latest CI · main push"}</h2>
          <span className="font-mono font-semibold text-sm" style={resultColor(run.conclusion ?? run.status)}>{run.conclusion ?? run.status}</span>
        </div>
        <p className="text-xs font-mono break-all">{run.revision}</p>
        <p className="text-xs" style={muted}>Run #{run.id} · attempt {run.attempt} · {formatUtcTimestamp(run.updatedAt, locale)}</p>
        <a href={runUrl(QA_REPOSITORY, run.id)} target="_blank" rel="noopener noreferrer" className="text-xs underline" style={accent}>{id ? "Buka CI di GitHub" : "Open CI on GitHub"}</a>
      </section>
      {scopes.map((scope) => {
        const job = run.jobs[scope];
        const artifact = run.artifacts[scope];
        const report = reports[scope];
        return <section key={scope} className="rounded-lg border p-4" style={panel}>
          <div className="flex justify-between gap-2 items-center">
            <h2 className="text-sm font-medium">{scope === "api" ? "API regression" : "Web regression"}</h2>
            <span style={resultColor(job?.conclusion ?? job?.status ?? "")} className="font-mono text-xs">{job?.conclusion ?? job?.status ?? (id ? "belum tersedia" : "unavailable")}</span>
          </div>
          {artifact && !artifact.expired ? <p className="mt-2 text-xs">
            <a href={artifactUrl(QA_REPOSITORY, run.id, artifact.id)} target="_blank" rel="noopener noreferrer" className="underline" style={accent}>{artifact.name}</a>
            <span style={muted}> · {id ? "berakhir" : "expires"} {formatUtcTimestamp(artifact.expiresAt, locale)}</span>
          </p> : <p className="mt-2 text-xs" style={muted}>{id ? "Artifact belum tersedia / kedaluwarsa." : "Artifact unavailable / expired."}</p>}
          {report ? <QaEvidenceDetails report={report} locale={locale} /> : <p className="mt-2 text-xs" style={muted}>
            {id ? "Jumlah tes belum diimpor. Unduh artifact dari GitHub, ekstrak, lalu pilih qa-report.json."
              : "Test counts not imported. Download the GitHub artifact, extract, then select qa-report.json."}
          </p>}
        </section>;
      })}
    </div>
  );
}

export function QaView() {
  const [locale, setLocale] = useState<Locale>("id");
  const [auth, setAuth] = useState<"loading" | "allowed" | "denied">("loading");
  const [run, setRun] = useState<QaRun | null>(null);
  const [reports, setReports] = useState<Partial<Record<QaScope, QaEvidence>>>({});
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [last, setLast] = useState<string>();
  const [error, setError] = useState<string>();
  const [importError, setImportError] = useState<string>();
  const [importing, setImporting] = useState(false);
  const importGeneration = useRef(0);
  const id = locale === "id";
  const t = getMessages(locale);

  useEffect(() => {
    applyTheme(readInitialTheme());
    const controller = new AbortController();
    apiFetch<AuthResponse>("/auth/me", { cache: "no-store", signal: controller.signal })
      .then((me) => {
        if (controller.signal.aborted) return;
        setLocale(me.user.locale);
        setAuth(me.user.role === "admin" ? "allowed" : "denied");
      })
      .catch(() => { if (!controller.signal.aborted) setAuth("denied"); });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (auth !== "allowed") return;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 12000);
    let active = true;
    setBusy(true);
    setError(undefined);
    fetchQaRun(QA_REPOSITORY, controller.signal)
      .then((value) => {
        if (!active) return;
        importGeneration.current++;
        setImporting(false);
        setRun(value);
        setLast(new Date().toISOString());
        setReports({});
        setImportError(undefined);
      })
      .catch((err: unknown) => { if (active) setError(err instanceof Error ? err.message : "GitHub error"); })
      .finally(() => { if (active) setBusy(false); clearTimeout(timer); });
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [auth, refresh]);

  if (auth === "loading") return <main className="p-6 text-sm">{t.loading}</main>;
  if (auth !== "allowed") return <main className="mx-auto max-w-3xl p-6 space-y-3 text-sm">
    <p>{id ? "QA Workspace tersedia untuk administrator." : "QA Workspace is available to administrators."}</p>
    <Link href="/" className="underline" style={accent}>{t.backToChat}</Link>
  </main>;

  const importFile = async (files: FileList | null) => {
    if (!run || !files?.length || busy) return;
    const generation = ++importGeneration.current;
    setImporting(true);
    setImportError(undefined);
    try {
      if (files.length > 2) throw new Error("Select at most two report files");
      const parsed: Partial<Record<QaScope, QaEvidence>> = {};
      for (const file of Array.from(files)) {
        if (file.size > MAX_EVIDENCE_BYTES) throw new Error("Report exceeds 128 KiB");
        const report = parseQaEvidence(JSON.parse(await file.text()), run);
        if (parsed[report.scope]) throw new Error("Duplicate report scope");
        parsed[report.scope] = report;
      }
      if (generation === importGeneration.current) setReports((prev) => ({ ...prev, ...parsed }));
    } catch (e) {
      if (generation === importGeneration.current) setImportError(e instanceof Error ? e.message : "Invalid report");
    } finally {
      if (generation === importGeneration.current) setImporting(false);
    }
  };

  return <main className="mx-auto max-w-4xl px-5 py-8 space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-3 border-b pb-4" style={{ borderColor: "var(--border)" }}>
      <div><h1 className="text-lg font-semibold">QA Workspace</h1><p className="text-xs mt-1" style={muted}>{QA_REPOSITORY} · GitHub Actions</p></div>
      <div className="flex items-center gap-3">
        <button type="button" disabled={busy || importing} onClick={() => { importGeneration.current++; setRefresh((v) => v + 1); }} className="rounded-md border px-3 py-1.5 text-xs disabled:opacity-50" style={{ borderColor: "var(--border)", ...accent }}>{busy ? t.loading : "Refresh"}</button>
        <Link href="/" className="underline text-xs" style={accent}>{t.backToChat}</Link>
      </div>
    </header>
    <div className="space-y-1 text-xs" style={muted}>
      <p>{id ? "Read-only: status langsung dari GitHub, tidak menjalankan tes atau model." : "Read-only: live GitHub status, no tests or models run."}</p>
      <p>{id ? "Refresh berhasil terakhir" : "Last successful refresh"}: {formatUtcTimestamp(last, locale)}</p>
      {error && <p role="alert" style={{ color: "var(--danger)" }}>{id ? "Refresh gagal; data bisa kedaluwarsa." : "Refresh failed; data may be stale."} ({error})</p>}
    </div>
    <QaRunnerPanel refresh={refresh} locale={locale} />
    {run ? <>
      <label className="block rounded-lg border p-3 text-xs space-y-2" style={panel}>
        <span className="block font-medium">{id ? "Impor bukti QA (JSON)" : "Import QA evidence (JSON)"}</span>
        <input type="file" accept=".json,application/json" multiple disabled={busy || importing}
          onChange={(e) => { void importFile(e.target.files); e.target.value = ""; }} className="max-w-full text-xs" />
        <span className="block" style={muted}>{id ? "File tetap di browser; tidak dikirim atau disimpan. Maks 2 file, 128 KiB per file, harus cocok dengan run dan revisi."
          : "Files stay in browser; not uploaded or stored. Up to 2 files, 128 KiB each, must match run and revision."}</span>
        {importError && <span role="alert" className="block" style={{ color: "var(--danger)" }}>{importError}</span>}
      </label>
      <QaRunSummary run={run} reports={reports} locale={locale} />
    </> : <p className="text-sm" style={muted}>{busy ? t.loading : id ? "Belum ada run CI yang dapat ditampilkan." : "No CI run available."}</p>}
    <p className="text-xs" style={muted}>{id ? "Hasil CI bukan bukti deployment production, audit keamanan penuh, atau kualitas model. Artifact adalah milik run, bukan verifikasi attempt; GitHub mungkin meminta login untuk download."
      : "CI results do not prove production deployment, full security, or model quality. Artifacts are run-level, not attempt verification; GitHub may require sign-in to download."}</p>
  </main>;
}
