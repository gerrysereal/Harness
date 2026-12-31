"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { ApiError, AuthResponse, apiFetch } from "@/lib/api";
import { Locale, getMessages } from "@/lib/i18n";
import { applyTheme, readInitialTheme } from "@/lib/theme";
import { UserUsageSummary, formatLatencyMs, formatUsd, formatUtcTimestamp, quotaPercent } from "@/lib/usage";

import { GatewayDiagnostics } from "@/components/GatewayDiagnostics";
import { UsageProfileBreakdown } from "./UsageProfileBreakdown";

export function UsageView() {
  const router = useRouter();
  const [data, setData] = useState<UserUsageSummary | null>(null);
  const [csrf, setCsrf] = useState("");
  const [locale, setLocale] = useState<Locale>("id");
  const [loading, setLoading] = useState(true);
  const [refreshKey, setRefreshKey] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [lastRefreshed, setLastRefreshed] = useState<string | undefined>();
  const [error, setError] = useState<string | null>(null);
  const t = getMessages(locale);

  useEffect(() => {
    applyTheme(readInitialTheme());
    let active = true;
    (async () => {
      try {
        const [me, summary] = await Promise.all([
          apiFetch<AuthResponse>("/auth/me"),
          apiFetch<UserUsageSummary>("/usage/me", { cache: "no-store" }),
        ]);
        if (!active) return;
        setCsrf(me.csrf_token);
        setLocale(me.user.locale);
        setData(summary);
        setLastRefreshed(new Date().toISOString());
        setError(null);
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : "Error");
          if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
            setData(null);
            setCsrf("");
          }
        }
      } finally {
        if (active) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [refreshKey]);

  if (loading) {
    return (
      <main className="mx-auto max-w-3xl p-6 text-sm" style={{ color: "var(--ink-muted)" }}>
        {t.loading}
      </main>
    );
  }

  if (!data) {
    return (
      <main className="mx-auto max-w-3xl p-6 text-sm">
        <p style={{ color: "var(--danger)" }}>{error ?? "Unauthorized"}</p>
        <Link href="/login" className="mt-3 inline-block underline" style={{ color: "var(--accent)" }}>
          {t.loginSubmit}
        </Link>
      </main>
    );
  }

  const id = locale === "id";
  const refresh = () => {
    setRefreshing(true);
    setRefreshKey((key) => key + 1);
  };
  const pct = quotaPercent(data.today_tokens_used, data.daily_token_quota);
  const models = data.today_by_model ?? data.by_model;
  const hasToday = data.today_by_model !== undefined;

  return (
    <main className="mx-auto max-w-3xl space-y-6 px-5 py-8">
      <header className="flex items-center justify-between border-b pb-4" style={{ borderColor: "var(--border)" }}>
        <h1 className="text-lg font-semibold">{t.usageTitle}</h1>
        <div className="flex items-center gap-3">
          <button type="button" disabled={refreshing} onClick={refresh}
            className="rounded-[var(--radius-sm)] border px-3 py-1.5 text-xs font-medium disabled:opacity-50"
            style={{ borderColor: "var(--border)", color: "var(--accent)" }}>
            {refreshing ? (id ? "Memuat…" : "Refreshing…") : "Refresh"}
          </button>
          <Link href="/" className="text-xs underline" style={{ color: "var(--accent)" }}>
            {t.backToChat}
          </Link>
        </div>
      </header>
      <div className="space-y-1 text-xs" style={{ color: "var(--ink-muted)" }}>
        <p>{id ? "Periode kuota" : "Quota window"}: {formatUtcTimestamp(data.quota_window_start, locale)} – {formatUtcTimestamp(data.quota_window_end, locale)}</p>
        <p>{id ? "Refresh terakhir berhasil" : "Last successful refresh"}: {formatUtcTimestamp(lastRefreshed, locale)}{data.as_of && <> · {id ? "Snapshot server" : "Server snapshot"}: {formatUtcTimestamp(data.as_of, locale)}</>}</p>
        {error && <p role="alert" style={{ color: "var(--danger)" }}>{id ? "Refresh gagal; data sebelumnya masih ditampilkan." : "Refresh failed; previous data is still displayed."}</p>}
      </div>

      <section
        className="rounded-[var(--radius-md)] border p-4"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="flex items-center justify-between text-xs">
          <span className="font-medium">{t.dailyQuota}</span>
          <span style={{ color: "var(--ink-muted)" }}>
            {data.today_tokens_used.toLocaleString()} / {data.daily_token_quota.toLocaleString()} tok ({pct}%)
          </span>
        </div>
        <div className="mt-2 h-2 overflow-hidden rounded" style={{ background: "var(--surface-muted)" }}>
          <div className="h-full" style={{ width: `${pct}%`, background: "var(--accent)" }} />
        </div>
        <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>
          {t.rateLimitLabel}: {data.rate_limit_rpm} req/min · {id ? "Historis tercatat" : "All-time recorded"}: {data.total_requests} req · Reset 00:00 UTC
          {(data.daily_cost_limit_usd ?? 0) > 0 && (
            <>
              {" "}· {locale === "id" ? "Budget tercatat hari ini" : "Recorded daily budget"}: {formatUsd(data.today_cost_usd)} / {formatUsd(data.daily_cost_limit_usd)}
            </>
          )}
        </p>
        {data.today_by_source && data.today_by_source.length > 0 && (
          <div className="mt-3 grid gap-2 sm:grid-cols-2 text-xs">
            {data.today_by_source.map((source) => (
              <div key={source.source} className="rounded-lg border px-3 py-2">
                <span className="font-medium">{source.source.toUpperCase()} · {id ? "periode ini" : "this period"}</span>
                <p className="mt-1 font-mono">{(source.tokens_in + source.tokens_out).toLocaleString()} tok · {source.requests} req</p>
                <p style={{ color: "var(--ink-muted)" }}>{source.tokens_in.toLocaleString()} in / {source.tokens_out.toLocaleString()} out · {source.cached_tokens.toLocaleString()} cached</p>
              </div>
            ))}
          </div>
        )}
        {data.today_usage_kind_tokens && (
          <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>
            {id ? "Asal token periode ini" : "Token provenance this period"}: {Object.entries(data.today_usage_kind_tokens).map(([kind, tokens]) =>
              `${kind}: ${tokens.toLocaleString()} tok`).join(" · ")}
          </p>
        )}
        <div className="mt-3 grid gap-2 sm:grid-cols-3 text-xs">
          <div className="rounded-lg border px-3 py-2" style={{ background: "var(--bg)", borderColor: "var(--border)" }}>
            <span className="text-[11px]" style={{ color: "var(--ink-muted)" }}>{locale === "id" ? "Biaya Tercatat (Estimasi)" : "Recorded Cost (Estimate)"}</span>
            <p className="mt-0.5 font-mono font-semibold">{formatUsd(data.total_cost_usd)}</p>
          </div>
          <div className="rounded-lg border px-3 py-2" style={{ background: "var(--bg)", borderColor: "var(--border)" }}>
            <span className="text-[11px]" style={{ color: "var(--ink-muted)" }}>{id ? "Cache provider (historis)" : "Provider cache (all time)"}</span>
            <p className="mt-0.5 font-mono font-semibold" style={{ color: "var(--ok)" }}>
              {(data.total_cached_tokens ?? 0).toLocaleString()} tok
            </p>
          </div>
          <div className="rounded-lg border px-3 py-2" style={{ background: "var(--bg)", borderColor: "var(--border)" }}>
            <span className="text-[11px]" style={{ color: "var(--ink-muted)" }}>{id ? "Estimasi hemat tercatat (historis)" : "Recorded savings estimate (all time)"}</span>
            <p className="mt-0.5 font-mono font-semibold" style={{ color: "var(--ok)" }}>
              {(data.total_tokens_saved ?? 0).toLocaleString()} tok
            </p>
          </div>
        </div>
        <p className="mt-3 text-xs leading-relaxed" style={{ color: "var(--ink-muted)" }}>
          {locale === "id" ? "Biaya dihitung dari harga model yang dikonfigurasi, bukan tagihan provider. $0 tidak selalu berarti gratis." : "Costs use configured model rates, not provider invoices. $0 does not necessarily mean free."}
          {(data.today_zero_cost_tokens ?? 0) > 0 && (
            <> {locale === "id" ? "Token dengan biaya tercatat $0 hari ini" : "Tokens with $0 recorded cost today"}: <span className="font-mono">{data.today_zero_cost_tokens?.toLocaleString()}</span>.</>
          )}
          {(data.total_zero_cost_tokens ?? 0) > 0 && (
            <> {locale === "id" ? "Historis" : "All time"}: <span className="font-mono">{data.total_zero_cost_tokens?.toLocaleString()}</span>.</>
          )}
        </p>
      </section>

      <UsageProfileBreakdown profiles={data.today_by_profile} locale={locale} />
      <GatewayDiagnostics items={data.gateway_diagnostics} locale={locale} />

      <section
        className="rounded-[var(--radius-md)] border p-4"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <h2 className="text-sm font-semibold">{t.byModelTitle} · {hasToday ? (id ? "periode kuota" : "quota period") : (id ? "historis" : "all time")}</h2>
        {models.length === 0 ? (
          <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>
            {t.emptyUsage}
          </p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b" style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}>
                  <th className="py-1.5">Model</th>
                  <th className="py-1.5">{id ? "Req tercatat" : "Recorded req"}</th>
                  <th className="py-1.5">In</th>
                  <th className="py-1.5">Cached</th>
                  <th className="py-1.5">Out</th>
                  <th className="py-1.5">{id ? "Biaya est." : "Cost est."}</th>
                  <th className="py-1.5">Avg</th>
                </tr>
              </thead>
              <tbody>
                {models.map((m) => (
                  <tr key={m.model_id} className="border-b last:border-0" style={{ borderColor: "var(--border)" }}>
                    <td className="py-2 font-mono">{m.model_id}</td>
                    <td className="py-2">{m.requests}</td>
                    <td className="py-2">{m.tokens_in.toLocaleString()}</td>
                    <td className="py-2" style={{ color: "var(--ok)" }}>{(m.cached_tokens ?? 0).toLocaleString()}</td>
                    <td className="py-2">{m.tokens_out.toLocaleString()}</td>
                    <td className="py-2 font-mono">{formatUsd(m.cost_usd)}</td>
                    <td className="py-2">{formatLatencyMs(m.avg_latency_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section
        className="rounded-[var(--radius-md)] border p-4"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <h2 className="text-sm font-semibold">{t.recentUsageTitle}</h2>
        <p className="mt-1 text-xs" style={{ color: "var(--ink-muted)" }}>
          {id ? "30 catatan terakhir, termasuk periode sebelumnya." : "Latest 30 recorded requests, including earlier periods."}
        </p>
        {data.recent.length === 0 ? (
          <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>
            {t.emptyUsage}
          </p>
        ) : (
          <ul className="mt-2 divide-y text-xs" style={{ borderColor: "var(--border)" }}>
            {data.recent.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <time className="w-full" dateTime={r.created_at} style={{ color: "var(--ink-muted)" }}>
                  {formatUtcTimestamp(r.created_at, locale)}
                </time>
                <span className="font-mono">{r.model_id} · {r.source.toUpperCase()}{r.source === "api" ? ` · ${r.api_profile ?? (id ? "profil tidak diketahui" : "unknown profile")}` : ""}</span>
                <span style={{ color: "var(--ink-muted)" }}>
                  {r.tokens_in} in / {r.tokens_out} out
                  {(r.cached_tokens ?? 0) > 0 ? ` · ${r.cached_tokens} cached` : ""}
                  {(r.cost_usd ?? 0) > 0 ? ` · ${formatUsd(r.cost_usd)}` : ""}
                  {r.cache_layer && r.cache_layer !== "none" ? ` · [${r.cache_layer}]` : ""}
                  {" "}· {formatLatencyMs(r.latency_ms)} · {r.status}
                  {r.usage_kind ? ` · ${r.usage_kind}` : " · provenance unknown"}
                  {(r.tokens_saved ?? 0) > 0
                    ? ` · ${r.tokens_saved} saved${r.status === "cache_hit" ? "" : " (est.)"}`
                    : ""}
                </span>
                {r.error_code && (
                  <span className="w-full font-mono" style={{ color: "var(--ink-muted)" }}>
                    {r.error_code}{r.upstream_status != null ? ` · upstream HTTP ${r.upstream_status}` : ""}
                    {r.request_id ? ` · ${r.request_id}` : ""}
                  </span>
                )}
                {r.context_saved_estimate != null && (
                  <span className="w-full font-mono" style={{ color: "var(--ink-muted)" }}>
                    {id ? "Est. kompresi lokal" : "Local compression est."}: {r.context_saved_estimate} tok
                  </span>
                )}
                {r.estimated_system_tokens != null && (
                  <span className="w-full font-mono" style={{ color: "var(--ink-muted)" }}>
                    Est: system {r.estimated_system_tokens} · messages {r.estimated_history_tokens ?? 0} · tool definitions {r.estimated_tool_tokens ?? 0}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section
        className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border p-4 text-xs"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <button
          type="button"
          onClick={async () => {
            const exported = await apiFetch<Record<string, unknown>>("/users/me/export");
            const blob = new Blob([JSON.stringify(exported, null, 2)], {
              type: "application/json",
            });
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = "harness-export.json";
            a.click();
            URL.revokeObjectURL(url);
          }}
          className="rounded-[var(--radius-sm)] border px-3 py-1.5 font-medium"
          style={{ borderColor: "var(--border)", color: "var(--accent)" }}
        >
          {id ? "Unduh data akun" : "Download account data"}
        </button>
        <button
          type="button"
          onClick={async () => {
            if (!window.confirm(t.confirmDelete)) return;
            await apiFetch<void>("/users/me", { method: "DELETE", csrfToken: csrf });
            router.push("/login");
          }}
          className="rounded-[var(--radius-sm)] border px-3 py-1.5 font-medium"
          style={{ borderColor: "var(--danger)", color: "var(--danger)" }}
        >
          {t.deleteAccount}
        </button>
      </section>
    </main>
  );
}
