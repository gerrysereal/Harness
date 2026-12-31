import { formatUtcTimestamp, type GatewayDiagnosticItem } from "@/lib/usage";
import type { Locale } from "@/lib/i18n";

export function GatewayDiagnostics({
  items,
  locale,
}: {
  items?: GatewayDiagnosticItem[];
  locale: Locale;
}) {
  const id = locale === "id";
  return (
    <section className="rounded-[var(--radius-md)] border p-4" style={{ background: "var(--surface)", borderColor: "var(--border)" }}>
      <h2 className="text-sm font-semibold">{id ? "Diagnostik gateway terbaru" : "Recent gateway diagnostics"}</h2>
      <p className="mt-1 text-xs" style={{ color: "var(--ink-muted)" }}>
        {id ? "Riwayat terpisah, hanya di memori server saat ini (maks. 24 jam; dapat hilang saat restart atau buffer penuh). Tidak masuk total kuota." : "Separate, current-server memory only (up to 24 hours; may disappear on restart or buffer eviction). Not included in quota totals."}
      </p>
      {items === undefined ? (
        <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>{id ? "Diagnostik belum tersedia dari backend." : "Diagnostics unavailable from backend."}</p>
      ) : !items.length ? (
        <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>
          {id ? "Tidak ada diagnostik yang tersedia. Ini bukan jaminan tidak ada selisih billing." : "No diagnostics available. This does not guarantee billing is reconciled."}
        </p>
      ) : (
        <ul className="mt-3 divide-y text-xs" style={{ borderColor: "var(--border)" }}>
          {items.map((item) => (
            <li key={item.request_id} className="space-y-1 py-2">
              <p className="font-medium">{item.kind === "local_rejection"
                ? (id ? "Ditolak lokal · belum dikirim ke provider" : "Locally rejected · not dispatched to provider")
                : (id ? "Pencatatan usage tidak pasti" : "Usage recording uncertain")}</p>
              <p className="font-mono break-all">{item.code}{item.http_status != null ? ` · HTTP ${item.http_status}` : ""} · {item.route} · {item.request_id}</p>
              <p style={{ color: "var(--ink-muted)" }}>
                {formatUtcTimestamp(item.created_at, locale)} · {item.tokens_in.toLocaleString()} in / {item.tokens_out.toLocaleString()} out · {item.cached_tokens.toLocaleString()} cached · {item.usage_kind}
              </p>
              {item.kind === "accounting_uncertain" && (
                <p style={{ color: "var(--danger)" }}>{id
                  ? "Cocokkan request ID dengan usage tersimpan dan catatan provider. Angka ini bukan tagihan atau bukti transaksi belum tersimpan; jangan kirim ulang hanya karena peringatan ini."
                  : "Compare the request ID with recorded usage and provider records. These counts are not an invoice or proof of a missing commit; do not resend solely because of this warning."}</p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
