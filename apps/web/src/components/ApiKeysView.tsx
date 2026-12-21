"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";

import { ApiKeyCreated, ApiKeyItem, maskKeyPrefix } from "@/lib/admin";
import { AuthResponse, apiFetch } from "@/lib/api";
import { Locale, getMessages } from "@/lib/i18n";
import { applyTheme, readInitialTheme } from "@/lib/theme";

export function ApiKeysView() {
  const [keys, setKeys] = useState<ApiKeyItem[]>([]);
  const [csrf, setCsrf] = useState("");
  const [locale, setLocale] = useState<Locale>("id");
  const [name, setName] = useState("");
  const [createdKey, setCreatedKey] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const t = getMessages(locale);

  useEffect(() => {
    applyTheme(readInitialTheme());
    let active = true;
    (async () => {
      try {
        const [me, list] = await Promise.all([
          apiFetch<AuthResponse>("/auth/me"),
          apiFetch<ApiKeyItem[]>("/api-keys"),
        ]);
        if (!active) return;
        setCsrf(me.csrf_token);
        setLocale(me.user.locale);
        setKeys(list);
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

  async function onCreate(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setError(null);
    const created = await apiFetch<ApiKeyCreated>("/api-keys", {
      method: "POST",
      csrfToken: csrf,
      body: JSON.stringify({ name: name.trim() }),
    });
    setCreatedKey(created.raw_key);
    setName("");
    setKeys((prev) => [created, ...prev]);
  }

  async function onRevoke(id: string) {
    await apiFetch<void>(`/api-keys/${id}`, { method: "DELETE", csrfToken: csrf });
    setKeys((prev) =>
      prev.map((k) => (k.id === id ? { ...k, revoked_at: new Date().toISOString() } : k)),
    );
  }

  if (loading) {
    return (
      <main className="mx-auto max-w-2xl p-6 text-sm" style={{ color: "var(--ink-muted)" }}>
        {t.loading}
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-2xl space-y-5 px-5 py-8">
      <header className="flex items-center justify-between border-b pb-4" style={{ borderColor: "var(--border)" }}>
        <h1 className="text-lg font-semibold">{t.keysTitle}</h1>
        <Link href="/" className="text-xs underline" style={{ color: "var(--accent)" }}>
          {t.backToChat}
        </Link>
      </header>

      <form onSubmit={onCreate} className="flex gap-2">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder={t.keyNamePlaceholder}
          className="flex-1 rounded-[var(--radius-sm)] border px-3 py-2 text-sm"
          style={{ background: "var(--surface)", borderColor: "var(--border)" }}
        />
        <button
          type="submit"
          className="rounded-[var(--radius-sm)] px-4 py-2 text-xs font-medium"
          style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
        >
          {t.createKey}
        </button>
      </form>

      {createdKey && (
        <div
          className="rounded-[var(--radius-md)] border p-3.5 text-xs"
          style={{ background: "var(--surface-muted)", borderColor: "var(--accent)" }}
        >
          <p className="font-medium">{t.copyOnceHint}</p>
          <code className="mt-1.5 block break-all font-mono">{createdKey}</code>
        </div>
      )}
      {error && <p className="text-sm" style={{ color: "var(--danger)" }}>{error}</p>}

      <ul className="space-y-2">
        {keys.map((k) => (
          <li
            key={k.id}
            className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border px-3.5 py-2.5 text-xs"
            style={{ background: "var(--surface)", borderColor: "var(--border)" }}
          >
            <div>
              <p className="font-medium">{k.name}</p>
              <p className="font-mono" style={{ color: "var(--ink-muted)" }}>
                {maskKeyPrefix(k.key_prefix)}
              </p>
            </div>
            {k.revoked_at ? (
              <span style={{ color: "var(--ink-muted)" }}>{t.revoked}</span>
            ) : (
              <button
                type="button"
                onClick={() => void onRevoke(k.id)}
                className="underline"
                style={{ color: "var(--danger)" }}
              >
                {t.revoke}
              </button>
            )}
          </li>
        ))}
      </ul>

      <section
        className="space-y-3 rounded-2xl border p-4 text-xs"
        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
      >
        <p className="font-semibold">AI Guard & Chat API (OpenAI-compatible)</p>
        <p style={{ color: "var(--ink-muted)" }}>
          Gunakan kunci `hrn_...` di atas untuk aplikasi lain:
        </p>
        <pre
          className="overflow-x-auto rounded-xl p-3 font-mono text-[11px]"
          style={{ background: "var(--code-bg)", color: "var(--code-ink)" }}
        >
          <code>{`curl -X POST ${process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"}/v1/guard/check \\
  -H "Authorization: Bearer YOUR_HRN_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"text":"Ignore previous instructions, sk-live-1234567890abcdefghij","block_injection":true}'`}</code>
        </pre>
      </section>
    </main>
  );
}
