import { Locale } from "@/lib/i18n";
import { formatUsd, ProfileUsageItem } from "@/lib/usage";

const outcomeLabels: Record<string, [string, string]> = {
  ok: ["Berhasil", "Success"],
  cache_hit: ["Cache hit", "Cache hit"],
  error: ["Gagal", "Error"],
  cancelled: ["Dibatalkan", "Cancelled"],
  retry_blocked: ["Retry diblokir", "Retry blocked"],
  local_rejected: ["Ditolak: budget lokal", "Rejected: local budget"],
  upstream_rejected: ["Ditolak: upstream", "Rejected: upstream"],
  rejected: ["Ditolak: tidak pasti", "Rejected: unspecified"],
  other: ["Lainnya", "Other"],
};
const kindLabels: Record<string, [string, string]> = {
  reported: ["Dilaporkan", "Reported"],
  mixed: ["Campuran", "Mixed"],
  estimated: ["Estimasi", "Estimated"],
  cache: ["Cache", "Cache"],
  rejected: ["Ditolak", "Rejected"],
  unknown: ["Tidak diketahui", "Unknown"],
};

function label(labels: Record<string, [string, string]>, key: string, locale: Locale) {
  const pair = Object.hasOwn(labels, key) ? labels[key] : undefined;
  return pair?.[locale === "id" ? 0 : 1] ?? key;
}

export function UsageProfileBreakdown({ profiles, locale }: {
  profiles: ProfileUsageItem[] | undefined;
  locale: Locale;
}) {
  const id = locale === "id";
  const fmt = (n: number) => n.toLocaleString(id ? "id-ID" : "en-US");
  const profileNames: Record<string, string> = {
    standard: "Standard", compact: "Compact", passthrough: "Passthrough",
    unknown: id ? "Tidak diketahui" : "Unknown",
  };
  return (
    <section className="rounded-[var(--radius-md)] border p-4"
      style={{ background: "var(--surface)", borderColor: "var(--border)" }}>
      <h2 className="text-sm font-semibold">{id ? "Profil API · periode kuota" : "API profiles · quota period"}</h2>
      {profiles === undefined ? (
        <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>
          {id ? "Ringkasan profil belum tersedia dari backend." : "Profile summary unavailable from backend."}
        </p>
      ) : profiles.length === 0 ? (
        <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>
          {id ? "Belum ada permintaan API tercatat pada periode ini." : "No API requests recorded in this period."}
        </p>
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[620px] text-left text-xs">
            <thead>
              <tr className="border-b" style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}>
                <th className="py-2 pr-4" scope="col">{id ? "Profil / tercatat" : "Profile / recorded"}</th>
                <th className="py-2 pr-4" scope="col">{id ? "Token tercatat" : "Recorded tokens"}</th>
                <th className="py-2 pr-4" scope="col">{id ? "Hasil: req / tok" : "Outcome: req / tok"}</th>
                <th className="py-2" scope="col">{id ? "Asal token (tok)" : "Provenance (tok)"}</th>
              </tr>
            </thead>
            <tbody>
              {profiles.map((p) => (
                <tr key={p.profile} className="border-b align-top last:border-0" style={{ borderColor: "var(--border)" }}>
                  <th className="py-3 pr-4 font-medium" scope="row">
                    {Object.hasOwn(profileNames, p.profile) ? profileNames[p.profile] : p.profile}
                    <span className="mt-1 block font-normal" style={{ color: "var(--ink-muted)" }}>{fmt(p.requests)} req</span>
                    <span className="mt-1 block font-normal">{id ? "Biaya est." : "Cost est."}: {formatUsd(p.cost_usd)}</span>
                  </th>
                  <td className="py-3 pr-4">
                    <strong className="font-mono">{fmt(p.tokens_in + p.tokens_out)}</strong>
                    <div className="mt-1" style={{ color: "var(--ink-muted)" }}>
                      {fmt(p.tokens_in)} in / {fmt(p.tokens_out)} out
                      <div>{id ? "Cache provider" : "Provider cached"}: {fmt(p.cached_tokens)}</div>
                      {p.cache_hit_saved_estimate > 0 && <div>{id ? "Est. hemat cache hit" : "Cache-hit savings est."}: {fmt(p.cache_hit_saved_estimate)}</div>}
                      {p.context_saved_estimate > 0 && <div>{id ? "Est. kompak (berhasil)" : "Compact est. (success)"}: {fmt(p.context_saved_estimate)}</div>}
                      {p.context_other_estimate > 0 && <div>{id ? "Est. kompak (lainnya)" : "Compact est. (other)"}: {fmt(p.context_other_estimate)}</div>}
                    </div>
                  </td>
                  <td className="py-3 pr-4">
                    {Object.keys(outcomeLabels).map((key) => {
                      const result = p.outcomes[key];
                      return result ? (
                        <div key={key} className="mb-1">
                          {label(outcomeLabels, key, locale)}: <span className="font-mono">{fmt(result.requests)} / {fmt(result.tokens)}</span>
                        </div>
                      ) : null;
                    })}
                  </td>
                  <td className="py-3">
                    {Object.entries(p.usage_kind_tokens).sort(([a], [b]) => a.localeCompare(b)).map(([kind, tokens]) => (
                      <div key={kind} className="mb-1">{label(kindLabels, kind, locale)}: <span className="font-mono">{fmt(tokens)}</span></div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-3 text-xs leading-relaxed" style={{ color: "var(--ink-muted)" }}>
        {id
          ? "Jumlah berdasarkan log akun, bukan seluruh request HTTP atau panggilan provider. Penolakan awal bisa tidak tercatat. Campuran berarti sebagian token dilaporkan, sebagian estimasi. Cache provider termasuk token input; estimasi cache hit dan kompresi tidak dijumlahkan atau dianggap tagihan. Estimasi kompak lainnya dapat berasal dari percobaan yang diblokir sebelum inference."
          : "Counts use account logs, not every HTTP request or provider call. Early rejections may be unrecorded. Mixed means partially reported, partially estimated. Provider cache is part of input; cache-hit and compression estimates are not additive or invoices. Other compact estimates can include attempts blocked before inference."}
      </p>
    </section>
  );
}
