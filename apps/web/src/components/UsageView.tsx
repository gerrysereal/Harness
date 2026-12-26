"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AuthResponse, apiFetch } from "@/lib/api";
import { Locale, getMessages } from "@/lib/i18n";
import { applyTheme, readInitialTheme } from "@/lib/theme";
import { UserUsageSummary, formatLatencyMs, formatUsd, quotaPercent } from "@/lib/usage";

export function UsageView() {
  const router = useRouter();
  const [data, setData] = useState<UserUsageSummary | null>(null);
  const [csrf, setCsrf] = useState("");
  const [locale, setLocale] = useState<Locale>("id");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const t = getMessages(locale);

  useEffect(() => {
    applyTheme(readInitialTheme());
    let active = true;
    (async () => {
      try {
        const [me, summary] = await Promise.all([
          apiFetch<AuthResponse>("/auth/me"),
          apiFetch<UserUsageSummary>("/usage/me"),
        ]);
        if (!active) return;
        setCsrf(me.csrf_token);
        setLocale(me.user.locale);
        setData(summary);
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Error");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  if (loading) {
    return (
      <main className="mx-auto max-w-3xl p-6 text-sm" style={{ color: "var(--ink-muted)" }}>
        {t.loading}
      </main>
    );
  }

  if (error || !data) {
    return (
      <main className="mx-auto max-w-3xl p-6 text-sm">
        <p style={{ color: "var(--danger)" }}>{error ?? "Unauthorized"}</p>
        <Link href="/login" className="mt-3 inline-block underline" style={{ color: "var(--accent)" }}>
          {t.loginSubmit}
        </Link>
      </main>
    );
  }

  const pct = quotaPercent(data.today_tokens_used, data.daily_token_quota);
  const models = data.today_by_model ?? data.by_model;
  const hasToday = data.today_by_model !== undefined;

  return (
    <main className="mx-auto max-w-3xl space-y-6 px-5 py-8">
      <header className="flex items-center justify-between border-b pb-4" style={{ borderColor: "var(--border)" }}>
        <h1 className="text-lg font-semibold">{t.usageTitle}</h1>
        <Link href="/" className="text-xs underline" style={{ color: "var(--accent)" }}>
          {t.backToChat}
        </Link>
      </header>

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
          {t.rateLimitLabel}: {data.rate_limit_rpm} req/min · Total historis: {data.total_requests} req · Reset 00:00 UTC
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
                <span className="font-medium">{source.source.toUpperCase()} · hari ini</span>
                <p className="mt-1 font-mono">{(source.tokens_in + source.tokens_out).toLocaleString()} tok · {source.requests} req</p>
                <p style={{ color: "var(--ink-muted)" }}>{source.tokens_in.toLocaleString()} in / {source.tokens_out.toLocaleString()} out · {source.cached_tokens.toLocaleString()} cached</p>
              </div>
            ))}
          </div>
        )}
        {data.today_usage_kind_tokens && (
          <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>
            Provenance hari ini: {Object.entries(data.today_usage_kind_tokens).map(([kind, tokens]) =>
              `${kind}: ${tokens.toLocaleString()} tok`).join(" · ")}
          </p>
        )}
        <div className="mt-3 grid gap-2 sm:grid-cols-3 text-xs">
          <div className="rounded-lg border px-3 py-2" style={{ background: "var(--bg)", borderColor: "var(--border)" }}>
            <span className="text-[11px]" style={{ color: "var(--ink-muted)" }}>{locale === "id" ? "Biaya Tercatat (Estimasi)" : "Recorded Cost (Estimate)"}</span>
            <p className="mt-0.5 font-mono font-semibold">{formatUsd(data.total_cost_usd)}</p>
          </div>
          <div className="rounded-lg border px-3 py-2" style={{ background: "var(--bg)", borderColor: "var(--border)" }}>
            <span className="text-[11px]" style={{ color: "var(--ink-muted)" }}>Provider Prompt Cache (historis)</span>
            <p className="mt-0.5 font-mono font-semibold" style={{ color: "var(--ok)" }}>
              {(data.total_cached_tokens ?? 0).toLocaleString()} tok
            </p>
          </div>
          <div className="rounded-lg border px-3 py-2" style={{ background: "var(--bg)", borderColor: "var(--border)" }}>
            <span className="text-[11px]" style={{ color: "var(--ink-muted)" }}>Total Token Dihemat (historis)</span>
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

      <section
        className="rounded-[var(--radius-md)] border p-4"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <h2 className="text-sm font-semibold">{t.byModelTitle} · {hasToday ? "hari ini (UTC)" : "historis"}</h2>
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
                  <th className="py-1.5">Req</th>
                  <th className="py-1.5">In</th>
                  <th className="py-1.5">Cached</th>
                  <th className="py-1.5">Out</th>
                  <th className="py-1.5">Biaya</th>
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
        {data.recent.length === 0 ? (
          <p className="mt-2 text-xs" style={{ color: "var(--ink-muted)" }}>
            {t.emptyUsage}
          </p>
        ) : (
          <ul className="mt-2 divide-y text-xs" style={{ borderColor: "var(--border)" }}>
            {data.recent.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span className="font-mono">{r.model_id} · {r.source.toUpperCase()}{r.api_profile ? ` · ${r.api_profile}` : ""}</span>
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
                    Context saved (est.): {r.context_saved_estimate} tok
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
          {t.exportData}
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
