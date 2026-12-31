"use client";

import { useEffect, useState } from "react";
import { ApiError, apiFetch } from "@/lib/api";
import type { ModelPublic } from "@/lib/chat";
import type { Locale } from "@/lib/i18n";
import { findingKey, SecurityFinding } from "@/lib/security-preview";

type Preview = {
  preview_key: string;
  model_id: string;
  system_estimate: number;
  finding_estimate: number;
  tool_estimate: number;
  input_estimate: number;
  configured_max_output: number;
  data: Record<string, string>;
};
type AnalysisResult = {
  model_id: string;
  request_id: string;
  analysis: string | null;
  finish_reason: string;
  usage: { prompt_tokens: number; completion_tokens: number; total_tokens: number; prompt_tokens_details?: {cached_tokens?: number} };
  cache: string;
  estimated_input: number;
  tokens_saved: number;
};
const path = "/admin/security/findings/analysis";

export function FindingAnalysisPanel({
  findings, revision, locale, csrf,
}: {findings: SecurityFinding[]; revision: number; locale: Locale; csrf: string}) {
  const [models, setModels] = useState<ModelPublic[]>([]);
  const [selected, setSelected] = useState("");
  const [model, setModel] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<number | null>(null);
  const id = locale === "id";
  const chosen = findings.find(f => findingKey(f) === selected);
  const hasFindings = findings.length > 0;
  useEffect(() => {
    if (!hasFindings) return;
    const controller = new AbortController();
    apiFetch<ModelPublic[]>("/models", { cache: "no-store", signal: controller.signal })
      .then(m => { if (!controller.signal.aborted) setModels(m.filter(x => x.id !== "auto")); })
      .catch(() => { if (!controller.signal.aborted) setError(0); });
    return () => controller.abort();
  }, [hasFindings]);

  function reset() {
    setPreview(null); setResult(null); setConfirmed(false); setError(null);
  }
  async function prepare() {
    if (!chosen || !model || !csrf || busy) return;
    reset();
    setBusy(true);
    try {
      const p = await apiFetch<Preview>(path + "/preview", {
        method: "POST", csrfToken: csrf, body: JSON.stringify({
          project: chosen.project, source_instance: chosen.source_instance, finding_id: chosen.finding_id,
          expected_revision: revision, model_id: model, locale,
        }),
      });
      setPreview(p);
    } catch (e) { setError(e instanceof ApiError ? e.status : 0); }
    finally { setBusy(false); }
  }
  async function run() {
    if (!chosen || !preview || !confirmed || busy) return;
    setBusy(true); setResult(null); setError(null); setConfirmed(false);
    try {
      setResult(await apiFetch<AnalysisResult>(path, {
        method: "POST", csrfToken: csrf, body: JSON.stringify({
          project: chosen.project, source_instance: chosen.source_instance, finding_id: chosen.finding_id,
          expected_revision: revision, model_id: model, locale, preview_key: preview.preview_key, confirm: true,
        }),
      }));
    } catch (e) {
      setError(e instanceof ApiError ? e.status : 0);
      if (e instanceof ApiError && e.status === 409) setPreview(null);
    } finally { setBusy(false); }
  }
  return <section className="rounded-lg border p-4 space-y-3 text-sm" style={{background:"var(--surface)",borderColor:"var(--border)"}}>
    <h2 className="font-semibold">{id ? "Analisis temuan dengan AI" : "AI finding analysis"}</h2>
    <p className="text-xs" style={{color:"var(--ink-muted)"}}>{id
      ? "Satu temuan tersimpan, satu model eksplisit. Tanpa tool, riwayat chat, HTTP mentah, atau eksekusi. Hasil adalah saran model, bukan verifikasi."
      : "One saved finding, one explicit model. No tools, chat history, raw HTTP, or execution. Output is model advice, not verification."}</p>
    {!findings.length ? <p className="text-xs">{id ? "Belum ada temuan yang ditinjau dan tersimpan. Preview demo tidak memakai model." : "No reviewed saved findings. Demo previews do not use a model."}</p> : <>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="text-xs space-y-1 min-w-0">
          <span className="block">{id ? "Temuan" : "Finding"}</span>
          <select className="block w-full rounded border p-2 bg-[var(--bg)]" disabled={busy} value={selected} onChange={e=>{setSelected(e.target.value);reset();}}>
            <option value="">{id ? "Pilih temuan" : "Select finding"}</option>
            {findings.map(f=><option key={findingKey(f)} value={findingKey(f)}>{f.title} · {f.project}/{f.finding_id}</option>)}
          </select>
        </label>
        <label className="text-xs space-y-1 min-w-0">
          <span className="block">Model</span>
          <select className="block w-full rounded border p-2 bg-[var(--bg)]" disabled={busy} value={model} onChange={e=>{setModel(e.target.value);reset();}}>
            <option value="">{id ? "Pilih model" : "Select model"}</option>
            {models.map(m=><option key={m.id} value={m.id}>{m.display_name}</option>)}
          </select>
        </label>
      </div>
      <button type="button" className="ui-button ui-secondary text-xs" disabled={!chosen || !model || busy} onClick={()=>void prepare()}>
        {id ? "Preview input (0 panggilan model)" : "Preview input (0 model calls)"}
      </button>
      {preview && <div className="space-y-2 border-t pt-3" style={{borderColor:"var(--border)"}}>
        <p className="font-mono text-xs">Input ~{preview.input_estimate} · System ~{preview.system_estimate} · Finding ~{preview.finding_estimate} · Tools 0</p>
        <p className="text-xs" style={{color:"var(--ink-muted)"}}>{id
          ? "Estimasi lokal, bukan tagihan. Output mengikuti konfigurasi model/API dan kuota yang tersisa. Cache identik hanya jika tersedia; tidak memakai semantic cache."
          : "Local estimate, not billing. Output follows model/API settings and remaining quota. Exact cache when available; no semantic cache."}</p>
        <p className="font-mono text-xs">{id ? "Maks output konfigurasi" : "Configured max output"}: {preview.configured_max_output}</p>
        <details className="rounded-md border p-3" style={{borderColor:"var(--border)"}} open>
          <summary className="text-xs font-medium">{id ? "Data yang dikirim ke model" : "Data sent to selected model"}</summary>
          <pre className="mt-2 text-xs whitespace-pre-wrap break-words">{JSON.stringify(preview.data,null,2)}</pre>
        </details>
        <label className="flex items-start gap-2 text-xs">
          <input type="checkbox" disabled={busy} checked={confirmed} onChange={e=>setConfirmed(e.target.checked)} />
          {id ? "Saya setuju metadata di atas dikirim ke provider model yang dipilih; panggilan bisa memakai token." : "I approve sending this metadata to the selected model provider; a call may consume tokens."}
        </label>
        <button type="button" className="ui-button ui-secondary text-xs" disabled={!confirmed || busy} onClick={()=>void run()}>
          {id ? "Analisis temuan" : "Analyze finding"}
        </button>
      </div>}
      {busy && <p role="status" className="text-xs">{id ? "Memproses..." : "Processing..."}</p>}
      {error!==null && <p role="alert" className="text-xs" style={{color:"var(--danger)"}}>{error===422
        ? (id ? "Metadata perlu ditinjau lagi (deteksi data sensitif/instruksi)." : "Review metadata again (sensitive data/instruction detected).")
        : error===409 ? (id ? "Temuan atau model berubah; buat preview lagi." : "Finding or model changed; preview again.")
          : (id ? "Permintaan gagal. Cek sesi, kuota, model dan Usage. Tidak ada retry otomatis; kegagalan provider mungkin tetap memakai token." : "Request failed. Check session, quota, model and Usage. No automatic retries; provider failures may still consume tokens.")}</p>}
      {result && <div className="space-y-2 border-t pt-3" style={{borderColor:"var(--border)"}}>
        <p className="text-xs font-mono">{result.model_id} · Cache {result.cache} · Input {result.usage.prompt_tokens} · Output {result.usage.completion_tokens} · {id ? "Cache provider" : "Provider cache read"} {result.usage.prompt_tokens_details?.cached_tokens ?? 0} · {id ? "Saved estimasi" : "Estimated saved"} {result.tokens_saved}</p>
        <p className="text-xs font-mono break-all">Request ID: {result.request_id}</p>
        <p className="text-xs" style={{color:"var(--ink-muted)"}}>{id ? "Hitungan gateway (provider atau estimasi). Saran belum diverifikasi; tidak mengubah status temuan." : "Gateway counts (provider or estimates). Advice is unverified and does not change finding status."}</p>
        {result.finish_reason !== "stop" && <p className="text-xs">{id ? "Respons mungkin belum lengkap." : "Response may be incomplete."}</p>}
        <pre className="whitespace-pre-wrap break-words text-sm">{result.analysis ?? (id ? "Tidak ada analisis." : "No analysis returned.")}</pre>
      </div>}
    </>}
  </section>;
}
