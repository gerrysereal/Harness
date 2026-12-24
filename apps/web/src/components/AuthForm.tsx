"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useEffect, useState } from "react";

import { HarnessMark, IconMoon, IconSun } from "@/components/Icons";
import { ApiError, AuthResponse, apiFetch } from "@/lib/api";
import { Locale, getMessages } from "@/lib/i18n";
import { ThemeMode, applyTheme, readInitialTheme } from "@/lib/theme";

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const router = useRouter();
  const [locale, setLocale] = useState<Locale>("id");
  const [theme, setTheme] = useState<ThemeMode>("dark");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const t = getMessages(locale);

  useEffect(() => {
    const initial = readInitialTheme();
    setTheme(initial);
    applyTheme(initial);
  }, []);

  function onToggleTheme() {
    const next: ThemeMode = theme === "dark" ? "light" : "dark";
    setTheme(next);
    applyTheme(next);
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const path = mode === "signup" ? "/auth/signup" : "/auth/login";
      const body =
        mode === "signup"
          ? { email, password, display_name: displayName, locale }
          : { email, password };
      await apiFetch<AuthResponse>(path, { method: "POST", body: JSON.stringify(body) });
      router.push("/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Terjadi kesalahan jaringan");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex min-h-dvh flex-col" style={{ background: "var(--bg)", color: "var(--ink)" }}>
      <header className="mx-auto flex h-14 w-full max-w-5xl items-center justify-between px-5">
        <Link
          href="/"
          className="inline-flex items-center gap-2 text-xs font-medium transition hover:opacity-80"
          style={{ color: "var(--ink-muted)" }}
        >
          <HarnessMark className="h-6 w-6" />
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            {t.appName}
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
                onClick={() => setLocale(lang)}
                className="rounded-md px-2 py-0.5 uppercase transition"
                style={{
                  background: locale === lang ? "var(--accent)" : "transparent",
                  color: locale === lang ? "var(--accent-ink)" : "var(--ink-muted)",
                }}
              >
                {lang}
              </button>
            ))}
          </div>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center px-5 pb-14 pt-6">
        <div
          className="rounded-2xl border p-7"
          style={{
            background: "var(--surface)",
            borderColor: "var(--border-strong)",
            boxShadow: "var(--shadow-composer)",
          }}
        >
          <div className="space-y-1">
            <h1 className="text-xl font-semibold tracking-tight">
              {mode === "signup" ? t.signupTitle : t.loginTitle}
            </h1>
            <p className="text-xs leading-relaxed" style={{ color: "var(--ink-muted)" }}>
              {mode === "signup"
                ? locale === "id"
                  ? "Akses obrolan multi-model, Knowledge Base RAG, kunci API pribadi, dan BYOK."
                  : "Access multi-model chat, Knowledge Base RAG, personal API keys, and BYOK."
                : locale === "id"
                  ? "Lanjutkan sesi ruang kerja AI Anda."
                  : "Continue to your AI workspace."}
            </p>
          </div>

          <form onSubmit={onSubmit} className="mt-6 space-y-4">
            {mode === "signup" && (
              <label className="block text-xs font-medium">
                <span style={{ color: "var(--ink-muted)" }}>{t.nameLabel}</span>
                <input
                  required
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder={locale === "id" ? "Nama panggilan Anda" : "Your display name"}
                  className="mt-1.5 w-full rounded-xl border px-3.5 py-2.5 text-sm outline-none transition focus:border-[var(--accent)]"
                  style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                />
              </label>
            )}
            <label className="block text-xs font-medium">
              <span style={{ color: "var(--ink-muted)" }}>{t.emailLabel}</span>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="nama@domain.com"
                className="mt-1.5 w-full rounded-xl border px-3.5 py-2.5 text-sm outline-none transition focus:border-[var(--accent)]"
                style={{ background: "var(--bg)", borderColor: "var(--border)" }}
              />
            </label>
            <label className="block text-xs font-medium">
              <span style={{ color: "var(--ink-muted)" }}>{t.passwordLabel}</span>
              <input
                type="password"
                required
                minLength={mode === "signup" ? 8 : 1}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={mode === "signup" ? "Min. 8 karakter" : "••••••••"}
                className="mt-1.5 w-full rounded-xl border px-3.5 py-2.5 text-sm outline-none transition focus:border-[var(--accent)]"
                style={{ background: "var(--bg)", borderColor: "var(--border)" }}
              />
            </label>
            {error && (
              <p
                className="rounded-xl border px-3 py-2 text-xs"
                style={{
                  background: "var(--danger-soft)",
                  borderColor: "var(--danger)",
                  color: "var(--danger)",
                }}
              >
                {error}
              </p>
            )}
            <button
              disabled={loading}
              className="w-full rounded-xl px-4 py-2.5 text-sm font-medium transition hover:opacity-90 disabled:opacity-60"
              style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
            >
              {loading ? t.submitting : mode === "signup" ? t.signupSubmit : t.loginSubmit}
            </button>
          </form>

          <p className="mt-5 text-center text-xs" style={{ color: "var(--ink-muted)" }}>
            <Link
              href={mode === "signup" ? "/login" : "/signup"}
              className="font-medium underline underline-offset-4"
              style={{ color: "var(--accent)" }}
            >
              {mode === "signup" ? t.haveAccountPrompt : t.noAccountPrompt}
            </Link>
          </p>
        </div>
      </main>
    </div>
  );
}
