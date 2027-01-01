"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { Locale } from "@/lib/i18n";
import { formatUtcTimestamp } from "@/lib/usage";
import type { Check, Report } from "@/components/QaRunnerPanel";

type Finding = {
  check_id: string;
  expected_status: number;
  status: "open" | "retested_pass";
  regression: boolean;
  first_failure_at: string;
  last_failure_at: string;
  last_failure_run_id: string;
  last_failure: Check;
  failure_count: number;
  last_observed_at: string;
  retested_at: string | null;
  checked_in_latest_run: boolean;
};

export type QaHistory = {
  project_id: string;
  retention_runs: number;
  retained_runs: number;
  reports: Report[];
  findings: Finding[];
};

export function QaHistoryResults({ data, locale }: { data: QaHistory; locale: Locale }) {
  const id = locale === "id";
  const muted = { color: "var(--ink-muted)" };
  const stamp = (value: string) => formatUtcTimestamp(value, locale);
  const open = data.findings.filter((f) => f.status === "open").length;
  return <div className="space-y-3 text-xs">
    <p style={muted}>
      {id ? "Run tersimpan" : "Retained runs"}: {data.retained_runs}/{data.retention_runs}.
      {" "}{id ? "Temuan hanya berdasarkan riwayat yang masih tersimpan; bukan hasil pemindaian keamanan."
        : "Findings use retained evidence only; not security scan results."}
    </p>
    <h4 className="font-medium">{id ? "Temuan QA" : "QA findings"} ({open} open)</h4>
    {data.findings.length === 0 ? <p style={muted}>{data.retained_runs === 0
      ? (id ? "Belum ada bukti untuk menilai temuan." : "No evidence to assess findings yet.")
      : (id ? "Tidak ada kegagalan teramati dalam riwayat ini." : "No failures observed in this history.")}</p> :
      <div className="max-h-96 overflow-auto space-y-2">
        {data.findings.map((f) => <article className="rounded-md border p-2 space-y-1" style={{ borderColor: "var(--border)" }}
          key={f.check_id + ":" + f.expected_status + ":" + (f.last_failure.header_policy ?? "")}>
          <div className="flex flex-wrap justify-between gap-2">
            <span className="font-mono">{f.check_id} · HTTP {f.expected_status}{f.last_failure.header_policy && " · " + f.last_failure.header_policy}</span>
            <span style={{ color: f.status === "open" ? "var(--danger)" : "var(--ok)" }}>
              {f.status === "open" ? "Open" : "Retest passed"}
            </span>
          </div>
          <p style={muted}>{f.regression ? (id ? "Regresi teramati" : "Observed regression") : (id ? "Belum ada bukti lulus sebelumnya" : "No earlier pass in retained evidence")} · {f.failure_count} {id ? "kegagalan" : "failures"}</p>
          <p className="font-mono">{f.last_failure.outcome} · {f.last_failure.code} · HTTP {f.last_failure.actual_status ?? "—"}/{f.expected_status}</p>
          {f.last_failure.header_issues?.length ? <p className="font-mono">{f.last_failure.header_issues.join(" · ")}</p> : null}
          <p style={muted}>{id ? "Gagal pertama" : "First failure"}: {stamp(f.first_failure_at)} · {id ? "Gagal terakhir" : "Last failure"}: {stamp(f.last_failure_at)}</p>
          <p className="font-mono break-all" style={muted}>Run {f.last_failure_run_id}</p>
          {f.retested_at && <p style={muted}>{id ? "Lulus retest" : "Passed retest"}: {stamp(f.retested_at)}</p>}
          {!f.checked_in_latest_run && <p style={muted}>{id ? "Tidak diperiksa dalam run terakhir" : "Not checked in latest run"} · {stamp(f.last_observed_at)}</p>}
        </article>)}
      </div>}
    <h4 className="font-medium">{id ? "Riwayat run" : "Run history"} ({data.reports.length})</h4>
    {data.reports.length === 0 ? <p style={muted}>{id ? "Belum ada riwayat." : "No history yet."}</p> :
      <div className="max-h-96 overflow-auto space-y-1">
        {data.reports.map((row) => {
          const checks = row.report.checks;
          const passed = checks.filter((c) => c.outcome === "passed").length;
          return <details key={row.report.finished_at + row.report.run_id} className="rounded-md border p-2" style={{ borderColor: "var(--border)" }}>
            <summary className="cursor-pointer">
              <span style={muted}>{stamp(row.report.finished_at)} · </span>
              <span className="font-mono" style={{ color: passed === checks.length ? "var(--ok)" : "var(--danger)" }}>{passed}/{checks.length} passed</span>
              {" · "}{checks.filter((c) => c.outcome === "failed").length} failed · {checks.filter((c) => c.outcome === "error").length} error
            </summary>
            <p className="font-mono break-all mt-2" style={muted}>Run {row.report.run_id}</p>
            {checks.map((c) => <p key={c.check_id} className="font-mono mt-1">{c.check_id}: {c.outcome} · HTTP {c.actual_status ?? "—"}/{c.expected_status} · {c.code} · {c.latency_ms} ms{c.header_policy && " · " + c.header_policy}{c.header_issues?.length ? " · " + c.header_issues.join(" · ") : ""}</p>)}
          </details>;
        })}
      </div>}
  </div>;
}

function ProjectHistory({ project, refresh, locale }: { project: string; refresh: number; locale: Locale }) {
  const [data, setData] = useState<QaHistory>();
  const [error, setError] = useState(false);
  const id = locale === "id";
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setData(undefined);
    setError(false);
    apiFetch<QaHistory>("/admin/qa/runner/history?project_id=" + encodeURIComponent(project), { cache: "no-store", signal: controller.signal })
      .then((result) => {
        if (active) {
          if (result.project_id !== project) setError(true);
          else setData(result);
        }
      })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; controller.abort(); };
  }, [project, refresh]);
  if (error) return <p role="alert" className="text-xs" style={{ color: "var(--danger)" }}>{id ? "Riwayat tidak tersedia." : "History unavailable."}</p>;
  if (!data) return <p className="text-xs" style={{ color: "var(--ink-muted)" }}>{id ? "Memuat riwayat…" : "Loading history…"}</p>;
  return <QaHistoryResults data={data} locale={locale} />;
}

export function QaHistoryPanel({ projects, refresh, locale }: { projects: string[]; refresh: number; locale: Locale }) {
  const [selected, setSelected] = useState(projects[0] ?? "");
  const project = projects.includes(selected) ? selected : projects[0];
  if (!project) return null;
  return <div className="border-t pt-3 space-y-3" style={{ borderColor: "var(--border)" }}>
    <div className="flex flex-wrap justify-between items-center gap-2">
      <h3 className="text-sm font-medium">{locale === "id" ? "Riwayat & temuan" : "History & findings"}</h3>
      <label className="flex items-center gap-2 text-xs">
        {locale === "id" ? "Proyek" : "Project"}
        <select value={project} onChange={(event) => setSelected(event.target.value)} className="rounded-md border p-1 font-mono" style={{ background: "var(--surface)", borderColor: "var(--border)" }}>
          {projects.map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
      </label>
    </div>
    <ProjectHistory key={project + ":" + refresh} project={project} refresh={refresh} locale={locale} />
  </div>;
}
