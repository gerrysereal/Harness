"use client";

import Link from "next/link";

import { HarnessMark, IconMoon, IconSun } from "@/components/Icons";
import { Locale, Messages } from "@/lib/i18n";
import { ThemeMode } from "@/lib/theme";

interface LandingPageProps {
  locale: Locale;
  onChangeLocale: (lang: Locale) => void;
  theme: ThemeMode;
  onToggleTheme: () => void;
  error: string | null;
  t: Messages;
}

const CAPABILITIES: Record<
  Locale,
  Array<{ code: string; title: string; detail: string; spec: string }>
> = {
  id: [
    {
      code: "01",
      title: "Intelligent Model Router",
      detail:
        "Mode Auto memilih model tercepat untuk tanya ringan, coder untuk debugging, atau reasoning untuk arsitektur—dan beralih otomatis ke fallback bila upstream gagal.",
      spec: "fast · code · reasoning · vision",
    },
    {
      code: "02",
      title: "5-Layer Token Cache",
      detail:
        "Gabungan Exact Cache, Semantic Cache ringan, Context Summary Cache, Tool Cache, dan telemetri Provider KV-Cache agar kuota dan biaya API tetap terkendali.",
      spec: "< 2 ms lookup · 0 MB ML RAM",
    },
    {
      code: "03",
      title: "Advanced AI Guard",
      detail:
        "Sensor otomatis API key, JWT, kartu Luhn, NIK, NPWP, dan nomor HP Indonesia. Lengkap dengan custom blocklist, cooldown prompt injection, dan log audit tanpa teks mentah.",
      spec: "Input · Output · /v1/guard/check",
    },
    {
      code: "04",
      title: "Knowledge Base & Hybrid RAG",
      detail:
        "Indeks SOP, PDF, DOCX, dan catatan Markdown pribadi maupun global dengan pencarian hybrid BM25 + trigram serta sitasi [KB-1] terverifikasi di setiap jawaban.",
      spec: "Zero-IDOR · <untrusted_data>",
    },
    {
      code: "05",
      title: "Agent Mode & MCP Sandbox",
      detail:
        "Aktifkan mode Plan → Execute → Verify untuk analisis berat, atau hubungkan Remote MCP Server untuk audit keamanan TLS, SQL schema, dan repositori.",
      spec: "Bounded steps · Streamable HTTP",
    },
    {
      code: "06",
      title: "BYOK & OpenAI /v1 Gateway",
      detail:
        "Setiap pengguna dapat membawa kunci API sendiri yang terenkripsi, atau memakai endpoint /v1/chat/completions langsung dari OpenCode, Cursor, dan Cline.",
      spec: "Fernet encrypted · Anti-SSRF",
    },
  ],
  en: [
    {
      code: "01",
      title: "Intelligent Model Router",
      detail:
        "Auto mode routes each turn to fast, code, reasoning, or vision models in under a millisecond—with automatic fallback if an upstream provider fails.",
      spec: "fast · code · reasoning · vision",
    },
    {
      code: "02",
      title: "5-Layer Token Cache",
      detail:
        "Combines exact LRU, lightweight semantic cosine cache, persistent context summaries, read-only tool cache, and provider KV-cache telemetry.",
      spec: "< 2 ms lookup · 0 MB ML RAM",
    },
    {
      code: "03",
      title: "Advanced AI Guard",
      detail:
        "Redacts secrets, JWTs, Luhn cards, and Indonesian PII before prompts leave your server. Includes custom blocklists, injection cooldowns, and metadata-only audit logs.",
      spec: "Input · Output · /v1/guard/check",
    },
    {
      code: "04",
      title: "Knowledge Base & Hybrid RAG",
      detail:
        "Index private or shared SOPs, PDFs, DOCX, and Markdown with BM25 + char-trigram retrieval and grounded [KB-1] citations inside every answer.",
      spec: "Zero-IDOR · <untrusted_data>",
    },
    {
      code: "05",
      title: "Agent Mode & MCP Sandbox",
      detail:
        "Opt-in Plan → Execute → Verify orchestration for deep tasks, plus remote Streamable HTTP MCP servers for web security and SQL audits.",
      spec: "Bounded steps · Streamable HTTP",
    },
    {
      code: "06",
      title: "BYOK & OpenAI /v1 Gateway",
      detail:
        "Users can bring encrypted personal API keys or point OpenCode, Cursor, and Cline straight to Harness via standard OpenAI /v1 endpoints.",
      spec: "Fernet encrypted · Anti-SSRF",
    },
  ],
};

export function LandingPage({
  locale,
  onChangeLocale,
  theme,
  onToggleTheme,
  error,
  t,
}: LandingPageProps) {
  const isId = locale === "id";
  const items = CAPABILITIES[locale];

  return (
    <div className="min-h-dvh flex flex-col" style={{ background: "var(--bg)", color: "var(--ink)" }}>
      <header
        className="sticky top-0 z-20 border-b backdrop-blur-sm"
        style={{ borderColor: "var(--border)", background: "color-mix(in srgb, var(--bg) 88%, transparent)" }}
      >
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-5">
          <Link href="/" className="flex items-center gap-2.5">
            <HarnessMark className="h-7 w-7" />
            <span className="text-sm font-semibold tracking-tight">{t.appName}</span>
            <span
              className="hidden rounded border px-1.5 py-0.5 font-mono text-[10px] sm:inline-block"
              style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}
            >
              v1.3
            </span>
          </Link>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onToggleTheme}
              aria-label="Toggle theme"
              className="rounded-lg p-1.5 transition hover:bg-[var(--surface-muted)]"
              style={{ color: "var(--ink-muted)" }}
            >
              {theme === "dark" ? <IconSun className="h-4 w-4" /> : <IconMoon className="h-4 w-4" />}
            </button>

            <div
              className="inline-flex items-center rounded-lg border p-0.5 text-[11px] font-medium"
              style={{ borderColor: "var(--border)", background: "var(--surface)" }}
              role="group"
              aria-label="Language"
            >
              {(["id", "en"] as const).map((lang) => (
                <button
                  key={lang}
                  type="button"
                  onClick={() => onChangeLocale(lang)}
                  className="rounded-md px-1.5 py-0.5 uppercase transition"
                  style={{
                    background: locale === lang ? "var(--accent)" : "transparent",
                    color: locale === lang ? "var(--accent-ink)" : "var(--ink-muted)",
                  }}
                >
                  {lang}
                </button>
              ))}
            </div>

            <Link
              href="/login"
              className="rounded-lg px-3 py-1.5 text-xs font-medium transition hover:bg-[var(--surface-muted)]"
              style={{ color: "var(--ink)" }}
            >
              {t.loginSubmit}
            </Link>
            <Link
              href="/signup"
              className="rounded-lg px-3.5 py-1.5 text-xs font-medium transition hover:opacity-90"
              style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
            >
              {t.signupSubmit}
            </Link>
          </div>
        </div>
      </header>

      <main className="flex-1">
        <section className="mx-auto max-w-6xl px-5 pb-16 pt-12 sm:pt-20">
          <div className="grid items-start gap-12 lg:grid-cols-12">
            <div className="space-y-6 lg:col-span-6">
              <div className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                <span className="h-1.5 w-1.5 rounded-full" style={{ background: "var(--ok)" }} />
                <span>{isId ? "Self-Hosted AI Workspace & Gateway" : "Self-Hosted AI Workspace & Gateway"}</span>
              </div>

              <h1 className="text-3xl font-semibold leading-[1.12] tracking-tight sm:text-5xl">
                {isId
                  ? "Satu ruang kerja untuk semua model AI Anda."
                  : "One workspace for every model you run."}
              </h1>

              <p className="max-w-xl text-sm leading-7 sm:text-base" style={{ color: "var(--ink-muted)" }}>
                {isId
                  ? "Gabungkan LLM lokal (Ollama) dan API pihak ketiga dengan router otomatis, 5-layer cache hemat token, AI Guard PII Indonesia, Knowledge Base RAG, serta gateway OpenAI /v1 untuk editor kode Anda."
                  : "Connect local LLMs and third-party OpenAI-compatible APIs with sub-millisecond model routing, 5-layer token caching, AI Guard, hybrid RAG, and a drop-in /v1 gateway."}
              </p>

              {error && (
                <p
                  className="rounded-lg border px-3.5 py-2 text-xs"
                  style={{ background: "var(--danger-soft)", borderColor: "var(--danger)", color: "var(--danger)" }}
                >
                  {error}
                </p>
              )}

              <div className="flex flex-wrap items-center gap-3 pt-1">
                <Link
                  href="/signup"
                  className="inline-flex items-center justify-center rounded-xl px-5 py-2.5 text-sm font-medium transition hover:opacity-90"
                  style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
                >
                  {isId ? "Buat akun gratis" : "Create account"}
                </Link>
                <Link
                  href="/login"
                  className="inline-flex items-center justify-center rounded-xl border px-5 py-2.5 text-sm font-medium transition hover:bg-[var(--surface-muted)]"
                  style={{ borderColor: "var(--border-strong)", color: "var(--ink)" }}
                >
                  {isId ? "Masuk ke ruang kerja" : "Sign in to workspace"}
                </Link>
              </div>

              <div
                className="flex flex-wrap gap-x-5 gap-y-2 border-t pt-5 font-mono text-[11px]"
                style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}
              >
                <span>OpenAI /v1</span>
                <span>BYOK Terenkripsi</span>
                <span>PostgreSQL 16</span>
                <span>Zero-IDOR</span>
                <span>MCP Sandbox</span>
              </div>
            </div>

            <div className="lg:col-span-6">
              <div
                className="overflow-hidden rounded-2xl border"
                style={{
                  background: "var(--surface)",
                  borderColor: "var(--border-strong)",
                  boxShadow: "var(--shadow-composer)",
                }}
              >
                <div
                  className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5 font-mono text-[11px]"
                  style={{ background: "var(--sidebar)", borderColor: "var(--border)" }}
                >
                  <span style={{ color: "var(--ink)" }}>audit-postgres-api.chat</span>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className="rounded border px-1.5 py-0.5"
                      style={{ borderColor: "var(--accent)", color: "var(--accent)", background: "var(--accent-soft)" }}
                    >
                      Auto:code → deepseek-v4-pro
                    </span>
                    <span
                      className="rounded border px-1.5 py-0.5"
                      style={{ borderColor: "var(--border)", color: "var(--ok)" }}
                    >
                      Hemat 1.040 tok
                    </span>
                  </div>
                </div>

                <div className="space-y-4 p-5 text-xs leading-relaxed">
                  <div className="flex justify-end">
                    <div
                      className="max-w-[85%] rounded-xl px-3.5 py-2"
                      style={{ background: "var(--user-bubble)" }}
                    >
                      {isId
                        ? "Audit query orders ini berdasarkan SOP Database dan cek apakah ada risiko IDOR."
                        : "Audit this orders query against our Database SOP and check for IDOR risk."}
                    </div>
                  </div>

                  <div className="space-y-2.5">
                    <div
                      className="flex flex-wrap items-center gap-2 font-mono text-[11px]"
                      style={{ color: "var(--ink-muted)" }}
                    >
                      <span
                        className="rounded border px-2 py-0.5"
                        style={{ borderColor: "var(--border)", color: "var(--accent)" }}
                      >
                        [KB-1] SOP-PostgreSQL.md #2 · 94%
                      </span>
                      <span
                        className="rounded border px-2 py-0.5"
                        style={{ borderColor: "var(--border)", color: "var(--ok)" }}
                      >
                        AI Guard: Bersih
                      </span>
                    </div>

                    <p style={{ color: "var(--ink)" }}>
                      {isId ? (
                        <>
                          Query saat ini memfilter hanya berdasarkan <code>order_id</code> tanpa{" "}
                          <code>user_id</code>, sehingga rentan IDOR <strong>[KB-1]</strong>. Tambahkan
                          cakupan pemilik dan composite index:
                        </>
                      ) : (
                        <>
                          The query filters only by <code>order_id</code> without <code>user_id</code>,
                          creating an IDOR exposure <strong>[KB-1]</strong>. Scope by owner and add a
                          composite index:
                        </>
                      )}
                    </p>

                    <pre
                      className="overflow-x-auto rounded-xl border p-3.5 font-mono text-[11px] leading-5"
                      style={{
                        background: "var(--code-bg)",
                        color: "var(--code-ink)",
                        borderColor: "var(--border)",
                      }}
                    >
                      {`CREATE INDEX CONCURRENTLY idx_orders_user_created
  ON orders (user_id, created_at DESC);

SELECT id, total_usd, status
  FROM orders
 WHERE id = $1 AND user_id = $2;`}
                    </pre>

                    <div
                      className="flex flex-wrap items-center justify-between gap-2 border-t pt-2.5 font-mono text-[10px]"
                      style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}
                    >
                      <span>KV-Cache 820 tok · 184 tok out · $0.0004</span>
                      <span>Effort: Med · Eval Score 96%</span>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section className="border-t" style={{ borderColor: "var(--border)" }}>
          <div className="mx-auto max-w-6xl px-5 py-16">
            <div className="mb-8 flex flex-wrap items-end justify-between gap-4">
              <div>
                <p className="font-mono text-[11px] uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                  {isId ? "Arsitektur & Kapabilitas" : "Architecture & Capabilities"}
                </p>
                <h2 className="mt-1 text-xl font-semibold tracking-tight sm:text-2xl">
                  {isId
                    ? "Dirancang untuk kontrol penuh, kecepatan, dan efisiensi biaya."
                    : "Built for control, speed, and predictable cost."}
                </h2>
              </div>
              <p className="font-mono text-xs" style={{ color: "var(--ink-muted)" }}>
                {isId ? "Tanpa overhead ML · Jalan lancar di 2 vCPU / 4 GB RAM" : "Zero ML RAM overhead · Runs on 2 vCPU / 4 GB RAM"}
              </p>
            </div>

            <div
              className="grid gap-px overflow-hidden rounded-2xl border sm:grid-cols-2 lg:grid-cols-3"
              style={{ background: "var(--border)", borderColor: "var(--border)" }}
            >
              {items.map((item) => (
                <article
                  key={item.code}
                  className="flex flex-col justify-between gap-4 p-6"
                  style={{ background: "var(--bg)" }}
                >
                  <div className="space-y-2.5">
                    <span className="font-mono text-[11px]" style={{ color: "var(--ink-muted)" }}>
                      {item.code}
                    </span>
                    <h3 className="text-sm font-semibold tracking-tight">{item.title}</h3>
                    <p className="text-xs leading-6" style={{ color: "var(--ink-muted)" }}>
                      {item.detail}
                    </p>
                  </div>
                  <p className="font-mono text-[11px]" style={{ color: "var(--accent)" }}>
                    {item.spec}
                  </p>
                </article>
              ))}
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t" style={{ borderColor: "var(--border)" }}>
        <div
          className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-5 py-6 text-xs"
          style={{ color: "var(--ink-muted)" }}
        >
          <div className="flex items-center gap-2">
            <HarnessMark className="h-5 w-5" />
            <span className="font-medium" style={{ color: "var(--ink)" }}>
              Harness
            </span>
            <span>·</span>
            <span>{isId ? "Ruang kerja AI self-hosted" : "Self-hosted AI workspace"}</span>
          </div>
          <div className="flex items-center gap-4">
            <Link href="/login" className="transition hover:text-[var(--ink)]">
              {t.loginSubmit}
            </Link>
            <Link href="/signup" className="transition hover:text-[var(--ink)]">
              {t.signupSubmit}
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
