"use client";

import { useEffect, useState } from "react";
import { ApiError, apiFetch } from "@/lib/api";
import { Locale } from "@/lib/i18n";
import { formatUtcTimestamp } from "@/lib/usage";
import { QaHistoryPanel } from "@/components/QaHistoryPanel";

export type Check = {
  check_id: string;
  outcome: "passed" | "failed" | "error";
  code: string;
  expected_status: number;
  actual_status: number | null;
  latency_ms: number;
  header_policy?: "api-security-v1" | null;
  header_issues?: string[];
};
export type Report = {
  received_at: string;
  report: {
    project_id: string;
    run_id: string;
    started_at: string;
    finished_at: string;
    checks: Check[];
  };
};
type Summary = { enabled: boolean; projects: string[]; reports: Report[] };

export function QaRunnerResults({ data, locale }: { data: Summary; locale: Locale }) {
  const id = locale === "id";
  const muted = { color: "var(--ink-muted)" };
  if (!data.enabled) return <p className="text-xs" style={muted}>
    {id ? "Runner belum diaktifkan pada backend. CI GitHub tetap berfungsi."
      : "The runner is not enabled on the backend. GitHub CI remains available."}
  </p>;
  return <div className="space-y-3">
    {data.projects.map((project) => {
      const record = data.reports.find((r) => r.report.project_id === project);
      const checks = record?.report.checks ?? [];
      const passed = checks.filter((c) => c.outcome === "passed").length;
      const failed = checks.filter((c) => c.outcome === "failed").length;
      const errors = checks.filter((c) => c.outcome === "error").length;
      return <article key={project} className="rounded-md border p-3 space-y-2" style={{ borderColor: "var(--border)" }}>
        <div className="flex justify-between flex-wrap gap-2">
          <h3 className="font-mono text-sm font-medium">{project}</h3>
          {record && <span className="text-xs font-mono" style={{ color: passed === checks.length ? "var(--ok)" : "var(--danger)" }}>
            {passed}/{checks.length} passed · {failed} failed · {errors} error
          </span>}
        </div>
        {record ? <>
          <p className="text-xs" style={muted}>
            {id ? "Selesai" : "Finished"}: {formatUtcTimestamp(record.report.finished_at, locale)}
            {" · "}{id ? "Diterima" : "Received"}: {formatUtcTimestamp(record.received_at, locale)}
          </p>
          <p className="text-xs font-mono break-all" style={muted}>Run {record.report.run_id}</p>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[380px] text-xs text-left">
              <thead style={muted}><tr>{["Check", "Result", "HTTP", "ms", "Code"].map((h) => <th className="p-2" key={h}>{h}</th>)}</tr></thead>
              <tbody>{checks.map((c) => <tr className="border-t" key={c.check_id} style={{ borderColor: "var(--border)" }}>
                <td className="p-2 font-mono">{c.check_id}</td>
                <td className="p-2" style={{ color: c.outcome === "passed" ? "var(--ok)" : "var(--danger)" }}>{c.outcome}</td>
                <td className="p-2 font-mono">{c.actual_status ?? "—"} / {c.expected_status}</td>
                <td className="p-2">{c.latency_ms}</td>
                <td className="p-2 font-mono">{c.code}{c.header_policy && <div className="mt-1">{c.header_policy}</div>}{c.header_issues?.map(issue => <div className="mt-1" key={issue}>{issue}</div>)}</td>
              </tr>)}</tbody>
            </table>
          </div>
        </> : <p className="text-xs" style={muted}>{id ? "Belum ada laporan diterima." : "No report received."}</p>}
      </article>;
    })}
  </div>;
}

export function QaRunnerPanel({ refresh, locale }: { refresh: number; locale: Locale }) {
  const [data, setData] = useState<Summary>();
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(true);
  const id = locale === "id";
  const muted = { color: "var(--ink-muted)" };
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setLoading(true);
    setError(false);
    apiFetch<Summary>("/admin/qa/runner", { cache: "no-store", signal: controller.signal })
      .then((result) => { if (active) setData(result); })
      .catch((err: unknown) => {
        if (!active) return;
        setError(true);
        if (err instanceof ApiError && (err.status === 401 || err.status === 403)) setData(undefined);
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [refresh]);

  return <section className="rounded-lg border p-4 space-y-3" style={{ background: "var(--surface)", borderColor: "var(--border)" }}>
    <h2 className="text-sm font-medium">QA Runner · {id ? "regresi API" : "API regression"}</h2>
    <p className="text-xs" style={muted}>
      {id ? "Laporan terakhir dari worker terdaftar. Pemeriksaan kontrak GET dan baseline header opsional; bukan pemindaian keamanan. Refresh untuk melihat laporan terbaru."
        : "Latest reports from the configured worker. GET contracts and optional header baseline; not a security scan. Refresh for latest evidence."}
    </p>
    {loading && <p className="text-xs" style={muted}>{id ? "Memuat…" : "Loading…"}</p>}
    {error && <p role="alert" className="text-xs" style={{ color: "var(--danger)" }}>{id ? "Laporan tidak tersedia; data sebelumnya mungkin kedaluwarsa." : "Report unavailable; previous data may be stale."}</p>}
    {data && <QaRunnerResults data={data} locale={locale} />}
    {data?.enabled && data.projects.length > 0 && <QaHistoryPanel projects={data.projects} refresh={refresh} locale={locale} />}
  </section>;
}
