"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { Locale } from "@/lib/i18n";

type Provenance = "synthetic" | "operator-reviewed";
type Project = {
  id: string;
  project: string;
  source_instance: string;
  provenance: Provenance;
  created_at: string;
};
type Registry = {
  mode: "disabled" | "legacy" | "registry";
  source_instance: string | null;
  projects: Project[];
};
const path = "/admin/security/artex/projects";
const panel = { background: "var(--surface)", borderColor: "var(--border)" };
const muted = { color: "var(--ink-muted)" };

export function registryCanAdd(label: string, consent: boolean, count: number): boolean {
  return /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$/.test(label) && consent && count < 20;
}

export function ArtexProjectRegistry({ locale, csrf }: { locale: Locale; csrf: string }) {
  const id = locale === "id";
  const [registry, setRegistry] = useState<Registry | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState(false);
  const [project, setProject] = useState("");
  const [provenance, setProvenance] = useState<Provenance>("synthetic");
  const [consent, setConsent] = useState(false);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    setBusy(true);
    setError(false);
    try {
      const loaded = await apiFetch<Registry>(path, { cache: "no-store", signal });
      if (!signal?.aborted) setRegistry(loaded);
    } catch {
      if (!signal?.aborted) { setError(true); setRegistry(null); }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  async function mutate(body: object, remove = false) {
    if (busy || !registry || registry.mode === "disabled") return;
    setBusy(true);
    setError(false);
    try {
      await apiFetch(remove ? path + "/remove" : path, {
        method: "POST", csrfToken: csrf, body: JSON.stringify(body),
      });
      setConsent(false);
      if (!remove) setProject("");
      await refresh();
    } catch {
      setError(true);
      setBusy(false);
    }
  }

  return <section className="rounded-lg border p-4 space-y-3 text-sm" style={panel}>
    <div className="flex justify-between items-center gap-2">
      <h2 className="font-semibold">Project Registry · ARTEX</h2>
      <button className="ui-button ui-secondary text-xs" type="button" disabled={busy}
        onClick={() => void refresh()}>{id ? "Muat ulang" : "Refresh"}</button>
    </div>
    <p className="text-xs" style={muted}>{id
      ? "Daftar label penerimaan metadata saja. Tidak menyimpan URL target, menjalankan pengujian, atau membuktikan izin pengujian."
      : "Metadata intake labels only. No target URLs, test execution, or proof of testing authorization."}</p>
    {registry?.mode === "disabled" && <p className="text-xs" style={muted}>{id
      ? "Registry belum tersedia untuk akun ini." : "Registry unavailable for this account."}</p>}
    {registry && registry.mode !== "disabled" && <>
      <p className="text-xs" style={muted}>{registry.mode === "legacy"
        ? (id ? "Mode ENV lama aktif. Label dapat disiapkan, tetapi belum dipakai inbox." : "Legacy ENV mode active. Registry labels are not yet enforced.")
        : (id ? "Mode registry aktif. Inbox hanya menerima label dan provenance terdaftar." : "Registry mode active. Inbox accepts registered labels and provenance only.")}
        {" · "}{registry.source_instance} · {registry.projects.length}/20</p>
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-xs space-y-1">
          <span className="block">{id ? "Label proyek" : "Project label"}</span>
          <input className="rounded border p-2 bg-transparent" value={project} maxLength={80}
            disabled={busy} placeholder="synthetic-lab" onChange={e => { setProject(e.target.value); setConsent(false); }} />
        </label>
        <label className="text-xs space-y-1">
          <span className="block">Provenance</span>
          <select value={provenance} disabled={busy} className="rounded border p-2" style={panel}
            onChange={e => { setProvenance(e.target.value as Provenance); setConsent(false); }}>
            <option value="synthetic">Synthetic / demo</option>
            <option value="operator-reviewed">Operator-reviewed</option>
          </select>
        </label>
      </div>
      <label className="flex gap-2 items-start text-xs">
        <input type="checkbox" checked={consent} disabled={busy}
          onChange={e => setConsent(e.target.checked)} className="mt-0.5" />
        <span>{id ? "Saya mengizinkan penerimaan metadata yang ditinjau untuk proyek ini, atau data sintetis sesuai pilihan." :
          "I authorize intake of reviewed metadata for this project, or synthetic data as selected."}</span>
      </label>
      <button type="button" disabled={busy || !registryCanAdd(project, consent, registry.projects.length)}
        className="ui-button ui-secondary text-xs" onClick={() => void mutate({project, provenance, reviewed: true})}>
        {id ? "Daftarkan label" : "Register label"}
      </button>
      <div className="space-y-2">
        {registry.projects.map(p => <article key={p.id} className="flex justify-between items-start gap-3 rounded border p-3" style={{borderColor: "var(--border)"}}>
          <div className="min-w-0">
            <p className="font-mono break-all">{p.project}</p>
            <p className="text-xs break-all" style={muted}>{p.source_instance} · {p.provenance}
              {p.source_instance !== registry.source_instance && (id ? " · sumber lama" : " · old source")}</p>
          </div>
          <button type="button" className="ui-button ui-secondary text-xs" disabled={busy}
            onClick={() => { if (window.confirm(id ? "Cabut label intake? Preview yang sudah dimuat/disimpan tidak dihapus." :
              "Revoke intake label? Previously loaded/saved previews will not be deleted.")) void mutate({id: p.id, confirm: true}, true); }}>
            {id ? "Cabut" : "Revoke"}
          </button>
        </article>)}
      </div>
    </>}
    {busy && <p role="status" className="text-xs" style={muted}>{id ? "Memuat..." : "Loading..."}</p>}
    {error && <p role="alert" className="text-xs">{id
      ? "Registry tidak tersedia atau label konflik. Muat ulang sebelum mencoba lagi."
      : "Registry unavailable or label conflict. Refresh before retry."}</p>}
  </section>;
}
