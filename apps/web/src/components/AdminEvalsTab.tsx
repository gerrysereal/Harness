"use client";

import { FormEvent, useState } from "react";

import { IconTrash } from "@/components/Icons";
import { AdminModel, EvalRunItem, EvalSuiteItem } from "@/lib/admin";
import { apiFetch } from "@/lib/api";
import { formatLatencyMs, formatUsd } from "@/lib/usage";

interface Props {
  csrf: string;
  models: AdminModel[];
  suites: EvalSuiteItem[];
  runs: EvalRunItem[];
  onChanged: () => Promise<void>;
  onError: (msg: string | null) => void;
}

export function AdminEvalsTab({ csrf, models, suites, runs, onChanged, onError }: Props) {
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [prompt, setPrompt] = useState("");
  const [expected, setExpected] = useState("");
  const [forbidden, setForbidden] = useState("");
  const [selectedSuiteId, setSelectedSuiteId] = useState<string>(suites[0]?.id ?? "");
  const [selectedModels, setSelectedModels] = useState<Set<string>>(new Set());
  const [effort, setEffort] = useState<"low" | "medium" | "high">("low");
  const [running, setRunning] = useState(false);
  const [seeding, setSeeding] = useState(false);

  const enabledModels = models.filter((m) => m.enabled);
  const activeSuiteId = selectedSuiteId || suites[0]?.id || "";

  function toggleModel(id: string) {
    setSelectedModels((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else if (next.size < 6) next.add(id);
      return next;
    });
  }

  async function onSeedStarter() {
    setSeeding(true);
    onError(null);
    try {
      const created = await apiFetch<EvalSuiteItem>("/admin/evals/suites/seed", {
        method: "POST",
        csrfToken: csrf,
      });
      await onChanged();
      setSelectedSuiteId(created.id);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Gagal membuat suite starter");
    } finally {
      setSeeding(false);
    }
  }

  async function onCreateSuite(e: FormEvent) {
    e.preventDefault();
    onError(null);
    try {
      const created = await apiFetch<EvalSuiteItem>("/admin/evals/suites", {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({
          name: name.trim(),
          description: desc.trim(),
          cases: [
            {
              id: "case-1",
              prompt: prompt.trim(),
              expected_keywords: expected
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean),
              forbidden_keywords: forbidden
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean),
              max_tokens: 512,
            },
          ],
        }),
      });
      setName("");
      setDesc("");
      setPrompt("");
      setExpected("");
      setForbidden("");
      await onChanged();
      setSelectedSuiteId(created.id);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Gagal membuat eval suite");
    }
  }

  async function onDeleteSuite(id: string) {
    await apiFetch<void>(`/admin/evals/suites/${id}`, { method: "DELETE", csrfToken: csrf });
    await onChanged();
  }

  async function onRunBenchmark() {
    const mids = Array.from(selectedModels);
    if (!activeSuiteId || mids.length === 0) return;
    setRunning(true);
    onError(null);
    try {
      await apiFetch<EvalRunItem>(`/admin/evals/suites/${activeSuiteId}/run`, {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({ model_ids: mids, effort }),
      });
      await onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Benchmark gagal dijalankan");
    } finally {
      setRunning(false);
    }
  }

  async function onDeleteRun(id: string) {
    await apiFetch<void>(`/admin/evals/runs/${id}`, { method: "DELETE", csrfToken: csrf });
    await onChanged();
  }

  return (
    <div className="space-y-6 text-xs">
      <section
        className="space-y-4 rounded-2xl border p-5"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold">Evaluation &amp; Quality Assurance Benchmark</h2>
            <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
              Bandingkan kualitas jawaban, anti-halusinasi, keamanan AI Guard, latency, dan biaya USD antar model secara objektif.
            </p>
          </div>
          <button
            type="button"
            disabled={seeding}
            onClick={() => void onSeedStarter()}
            className="rounded-xl border px-3 py-1.5 font-medium transition hover:border-[var(--accent)]"
            style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--accent)" }}
          >
            {seeding ? "Membuat..." : "+ Buat Suite Starter (4 Kasus)"}
          </button>
        </div>

        {suites.length > 0 && (
          <div className="space-y-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="block font-medium">Pilih Eval Suite</span>
                <select
                  value={activeSuiteId}
                  onChange={(e) => setSelectedSuiteId(e.target.value)}
                  className="w-full rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
                  style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                >
                  {suites.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.cases.length} kasus)
                    </option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className="block font-medium">Effort Pengujian</span>
                <select
                  value={effort}
                  onChange={(e) => setEffort(e.target.value as "low" | "medium" | "high")}
                  className="w-full rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
                  style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                >
                  <option value="low">Low (cepat &amp; hemat)</option>
                  <option value="medium">Medium (seimbang)</option>
                  <option value="high">High (mendalam)</option>
                </select>
              </label>
            </div>

            <div className="space-y-1.5">
              <span className="block font-medium">
                Pilih Model untuk Dibandingkan ({selectedModels.size}/6 terpilih):
              </span>
              <div className="flex flex-wrap gap-1.5">
                {enabledModels.map((m) => {
                  const active = selectedModels.has(m.id);
                  return (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => toggleModel(m.id)}
                      className="rounded-full border px-2.5 py-1 font-mono text-[11px] transition hover:border-[var(--accent)]"
                      style={{
                        background: active ? "var(--accent-soft)" : "var(--bg)",
                        borderColor: active ? "var(--accent)" : "var(--border)",
                        color: active ? "var(--accent)" : "var(--ink)",
                      }}
                    >
                      {active ? "✓ " : ""}
                      {m.display_name}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="flex items-center justify-between gap-2">
              <button
                type="button"
                disabled={running || !activeSuiteId || selectedModels.size === 0}
                onClick={() => void onRunBenchmark()}
                className="rounded-xl px-5 py-2 font-semibold transition hover:opacity-90 disabled:opacity-45"
                style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
              >
                {running ? "Menjalankan benchmark..." : "Jalankan Benchmark"}
              </button>
              {activeSuiteId && (
                <button
                  type="button"
                  onClick={() => void onDeleteSuite(activeSuiteId)}
                  className="rounded-lg border px-3 py-1.5 font-medium"
                  style={{ borderColor: "var(--border)", color: "var(--danger)" }}
                >
                  Hapus Suite Terpilih
                </button>
              )}
            </div>
          </div>
        )}
      </section>

      <form
        onSubmit={onCreateSuite}
        className="grid gap-3 rounded-2xl border p-5 sm:grid-cols-2"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="sm:col-span-2">
          <h3 className="text-sm font-semibold">Buat Suite Uji Kustom</h3>
        </div>
        <input
          required
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Nama suite (mis. Uji Coding PHP + Postgres)"
          className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
          style={{ background: "var(--bg)", borderColor: "var(--border)" }}
        />
        <input
          value={desc}
          onChange={(e) => setDesc(e.target.value)}
          placeholder="Deskripsi singkat (opsional)"
          className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
          style={{ background: "var(--bg)", borderColor: "var(--border)" }}
        />
        <textarea
          required
          rows={2}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder="Prompt kasus uji..."
          className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)] sm:col-span-2"
          style={{ background: "var(--bg)", borderColor: "var(--border)" }}
        />
        <input
          value={expected}
          onChange={(e) => setExpected(e.target.value)}
          placeholder="Kata kunci wajib ada (pisah koma, mis. PDO, prepare)"
          className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
          style={{ background: "var(--bg)", borderColor: "var(--border)" }}
        />
        <input
          value={forbidden}
          onChange={(e) => setForbidden(e.target.value)}
          placeholder="Kata terlarang / halusinasi (pisah koma, opsional)"
          className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
          style={{ background: "var(--bg)", borderColor: "var(--border)" }}
        />
        <div className="sm:col-span-2">
          <button
            type="submit"
            className="rounded-xl px-4 py-2 font-semibold transition hover:opacity-90"
            style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
          >
            Simpan Suite Uji
          </button>
        </div>
      </form>

      {runs.length > 0 && (
        <section className="space-y-4">
          <h3 className="text-sm font-semibold">Riwayat Benchmark &amp; Leaderboard</h3>
          {runs.map((run) => (
            <div
              key={run.id}
              className="space-y-3 rounded-2xl border p-5"
              style={{ background: "var(--surface)", borderColor: "var(--border)" }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-sm font-semibold">{run.suite_name || "Eval Run"}</p>
                  <p className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
                    {new Date(run.created_at).toLocaleString()} · {run.model_ids.length} model
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void onDeleteRun(run.id)}
                  aria-label="Hapus hasil benchmark"
                  className="rounded-lg p-1.5 hover:bg-[var(--danger-soft)]"
                  style={{ color: "var(--danger)" }}
                >
                  <IconTrash className="h-4 w-4" />
                </button>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left">
                  <thead>
                    <tr className="border-b" style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}>
                      <th className="py-1.5">Model</th>
                      <th className="py-1.5">Skor</th>
                      <th className="py-1.5">Pass Rate</th>
                      <th className="py-1.5">Avg Latency</th>
                      <th className="py-1.5">Total Token</th>
                      <th className="py-1.5">Biaya</th>
                    </tr>
                  </thead>
                  <tbody>
                    {run.summary.map((row) => (
                      <tr key={row.model_id} className="border-b last:border-0" style={{ borderColor: "var(--border)" }}>
                        <td className="py-2 font-mono font-medium">{row.model_id}</td>
                        <td className="py-2 font-mono font-semibold" style={{ color: row.avg_score >= 70 ? "var(--ok)" : "var(--danger)" }}>
                          {row.avg_score}%
                        </td>
                        <td className="py-2 font-mono">{row.pass_rate}%</td>
                        <td className="py-2 font-mono">{formatLatencyMs(row.avg_latency_ms)}</td>
                        <td className="py-2 font-mono">{row.total_tokens.toLocaleString()}</td>
                        <td className="py-2 font-mono">{formatUsd(row.total_cost_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <details className="pt-1">
                <summary className="cursor-pointer font-medium" style={{ color: "var(--accent)" }}>
                  Lihat rincian per kasus ({run.results.length} hasil)
                </summary>
                <ul className="mt-2 space-y-1.5">
                  {run.results.map((r, idx) => (
                    <li
                      key={`${r.model_id}:${r.case_id}:${idx}`}
                      className="rounded-xl border p-2.5"
                      style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                        <span>
                          {r.model_id} · <strong>{r.case_id}</strong>
                        </span>
                        <span style={{ color: r.passed ? "var(--ok)" : "var(--danger)" }}>
                          {r.passed ? "PASS" : "FAIL"} ({r.score}%) · {formatLatencyMs(r.latency_ms)}
                        </span>
                      </div>
                      {r.error ? (
                        <p className="mt-1" style={{ color: "var(--danger)" }}>{r.error}</p>
                      ) : (
                        <p className="mt-1 line-clamp-2" style={{ color: "var(--ink-muted)" }}>{r.preview}</p>
                      )}
                    </li>
                  ))}
                </ul>
              </details>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
