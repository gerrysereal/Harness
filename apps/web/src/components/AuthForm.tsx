"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useEffect, useState } from "react";

import { HarnessMark } from "@/components/Icons";
import { ApiError, AuthResponse, apiFetch } from "@/lib/api";
import { Locale, getMessages } from "@/lib/i18n";
import { applyTheme, readInitialTheme } from "@/lib/theme";

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const router = useRouter();
  const [locale, setLocale] = useState<Locale>("id");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const t = getMessages(locale);

  useEffect(() => {
    applyTheme(readInitialTheme());
  }, []);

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
    <main className="mx-auto flex min-h-dvh max-w-md flex-col justify-center px-5 py-10">
      <div
        className="rounded-[var(--radius-lg)] border p-7"
        style={{
          background: "var(--surface)",
          borderColor: "var(--border)",
          boxShadow: "var(--shadow-composer)",
        }}
      >
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <HarnessMark className="h-8 w-8" />
            <h1 className="text-lg font-semibold tracking-tight">
              {mode === "signup" ? t.signupTitle : t.loginTitle}
            </h1>
          </div>
          <div
            className="inline-flex items-center rounded-lg border p-0.5 text-xs font-medium"
            style={{ borderColor: "var(--border)", background: "var(--bg)" }}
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
        <form onSubmit={onSubmit} className="mt-6 space-y-4">
          {mode === "signup" && (
            <label className="block text-xs font-medium">
              <span style={{ color: "var(--ink-muted)" }}>{t.nameLabel}</span>
              <input
                required
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                className="mt-1.5 w-full rounded-xl border px-3.5 py-2.5 text-sm outline-none focus:border-[var(--accent)]"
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
              className="mt-1.5 w-full rounded-xl border px-3.5 py-2.5 text-sm outline-none focus:border-[var(--accent)]"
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
              className="mt-1.5 w-full rounded-xl border px-3.5 py-2.5 text-sm outline-none focus:border-[var(--accent)]"
              style={{ background: "var(--bg)", borderColor: "var(--border)" }}
            />
          </label>
          {error && (
            <p className="rounded-xl px-3 py-2 text-xs" style={{ background: "var(--danger-soft)", color: "var(--danger)" }}>
              {error}
            </p>
          )}
          <button
            disabled={loading}
            className="w-full rounded-xl px-4 py-2.5 text-sm font-semibold transition hover:opacity-90 disabled:opacity-60"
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
  );
}
