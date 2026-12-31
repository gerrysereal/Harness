"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { ChatPanel } from "@/components/ChatPanel";
import {
  HarnessMark,
  IconMoon,
  IconPlus,
  IconSearch,
  IconSun,
  IconTrash,
} from "@/components/Icons";
import { LandingPage } from "@/components/LandingPage";
import { ApiError, AuthResponse, ConversationItem, UserPublic, apiFetch } from "@/lib/api";
import { ModelPublic } from "@/lib/chat";
import { Locale, getMessages } from "@/lib/i18n";
import { KbCollection } from "@/lib/kb";
import { ThemeMode, applyTheme, readInitialTheme } from "@/lib/theme";

export function WorkspaceShell() {
  const [user, setUser] = useState<UserPublic | null>(null);
  const [csrf, setCsrf] = useState("");
  const [convs, setConvs] = useState<ConversationItem[]>([]);
  const [models, setModels] = useState<ModelPublic[]>([]);
  const [kbCollections, setKbCollections] = useState<KbCollection[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [selectedModel, setSelectedModel] = useState("");
  const [query, setQuery] = useState("");
  const [locale, setLocale] = useState<Locale>("id");
  const [theme, setTheme] = useState<ThemeMode>("dark");
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const t = getMessages(locale);

  useEffect(() => {
    const initial = readInitialTheme();
    setTheme(initial);
    applyTheme(initial);
  }, []);

  const loadConvs = useCallback(async (q: string) => {
    const qs = q.trim() ? `?q=${encodeURIComponent(q.trim())}` : "";
    const list = await apiFetch<ConversationItem[]>(`/conversations${qs}`);
    setConvs(list);
    return list;
  }, []);

  useEffect(() => {
    let mounted = true;
    (async () => {
      try {
        const me = await apiFetch<AuthResponse>("/auth/me");
        if (!mounted) return;
        setUser(me.user);
        setCsrf(me.csrf_token);
        setLocale(me.user.locale);
        const [list, modelList, kbList] = await Promise.all([
          apiFetch<ConversationItem[]>("/conversations"),
          apiFetch<ModelPublic[]>("/models"),
          apiFetch<KbCollection[]>("/kb/collections").catch(() => []),
        ]);
        if (!mounted) return;
        setConvs(list);
        setModels(modelList);
        setKbCollections(kbList);
        if (modelList[0]) setSelectedModel(modelList[0].id);
        if (list[0]) {
          setActiveId(list[0].id);
        } else {
          const fresh = await apiFetch<ConversationItem>("/conversations", {
            method: "POST",
            csrfToken: me.csrf_token,
            body: JSON.stringify({
              title: getMessages(me.user.locale).newChat,
              model_id: modelList[0]?.id ?? null,
            }),
          });
          if (mounted) {
            setConvs([fresh]);
            setActiveId(fresh.id);
          }
        }
      } catch (err) {
        if (mounted && !(err instanceof ApiError && err.status === 401)) {
          setError(err instanceof Error ? err.message : "Gagal memuat data");
        }
      } finally {
        if (mounted) setLoading(false);
      }
    })();
    return () => {
      mounted = false;
    };
  }, []);

  async function onNewChat() {
    const created = await apiFetch<ConversationItem>("/conversations", {
      method: "POST",
      csrfToken: csrf,
      body: JSON.stringify({ title: t.newChat, model_id: selectedModel || null }),
    });
    setConvs((prev) => [created, ...prev]);
    setActiveId(created.id);
  }

  async function onDeleteConv(id: string) {
    await apiFetch<void>(`/conversations/${id}`, { method: "DELETE", csrfToken: csrf });
    setConvs((prev) => {
      const next = prev.filter((c) => c.id !== id);
      if (activeId === id) setActiveId(next[0]?.id ?? null);
      return next;
    });
  }

  async function onLogout() {
    await apiFetch<void>("/auth/logout", { method: "POST", csrfToken: csrf });
    setUser(null);
    setConvs([]);
    setActiveId(null);
  }

  function onToggleTheme() {
    const next: ThemeMode = theme === "dark" ? "light" : "dark";
    setTheme(next);
    applyTheme(next);
  }

  if (loading) {
    return (
      <main className="flex min-h-dvh items-center justify-center p-6 text-sm">
        <div className="flex items-center gap-2.5" style={{ color: "var(--ink-muted)" }}>
          <HarnessMark className="h-6 w-6 animate-pulse" />
          <span>{t.loading}</span>
        </div>
      </main>
    );
  }

  if (!user) {
    return (
      <LandingPage
        locale={locale}
        onChangeLocale={setLocale}
        theme={theme}
        onToggleTheme={onToggleTheme}
        error={error}
        t={t}
      />
    );
  }

  const activeConv = convs.find((c) => c.id === activeId);

  return (
    <div className="flex h-dvh overflow-hidden">
      {sidebarOpen && (
        <aside
          className="flex w-64 shrink-0 flex-col border-r p-3"
          style={{ background: "var(--sidebar)", borderColor: "var(--border)" }}
        >
          <div className="flex items-center justify-between px-1 py-1">
            <div className="flex items-center gap-2">
              <HarnessMark className="h-6 w-6" />
              <span className="text-base font-semibold tracking-tight">{t.appName}</span>
            </div>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={onToggleTheme}
                aria-label="Toggle theme"
                className="rounded-lg p-1.5 transition hover:bg-[var(--surface-muted)]"
                style={{ color: "var(--ink-muted)" }}
              >
                {theme === "dark" ? (
                  <IconSun className="h-4 w-4" />
                ) : (
                  <IconMoon className="h-4 w-4" />
                )}
              </button>
              <div
                className="inline-flex items-center rounded-lg border p-0.5 text-[11px] font-medium"
                style={{ borderColor: "var(--border)", background: "var(--bg)" }}
                role="group"
                aria-label="Language"
              >
                {(["id", "en"] as const).map((lang) => (
                  <button
                    key={lang}
                    type="button"
                    onClick={() => setLocale(lang)}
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
            </div>
          </div>

          <button
            type="button"
            onClick={onNewChat}
            className="mt-3 ui-button ui-secondary w-full"
            style={{
              background: "var(--surface)",
              borderColor: "var(--border-strong)",
              color: "var(--ink)",
            }}
          >
            <IconPlus className="h-3.5 w-3.5" style={{ color: "var(--accent)" }} />
            {t.newChat}
          </button>

          <div
            className="mt-2.5 flex items-center gap-2 rounded-[var(--radius-sm)] border px-2.5 py-1.5 transition focus-within:border-[var(--accent)]"
            style={{ background: "var(--bg)", borderColor: "var(--border)" }}
          >
            <IconSearch className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--ink-muted)" }} />
            <input
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                void loadConvs(e.target.value);
              }}
              placeholder={t.searchChats}
              className="w-full bg-transparent text-xs outline-none placeholder:text-[var(--ink-muted)]"
            />
          </div>

          <div
            className="mt-4 px-2 font-mono text-[10px] uppercase tracking-wider"
            style={{ color: "var(--ink-muted)" }}
          >
            {locale === "id" ? "Riwayat" : "History"}
          </div>

          <nav className="mt-1.5 flex-1 space-y-0.5 overflow-y-auto pr-0.5">
            {convs.length === 0 ? (
              <p className="px-2 py-4 text-center text-xs" style={{ color: "var(--ink-muted)" }}>
                {t.emptyChats}
              </p>
            ) : (
              convs.map((c) => {
                const isActive = c.id === activeId;
                return (
                  <div
                    key={c.id}
                    className="group relative flex items-center gap-1 rounded-lg px-2.5 py-2 text-xs transition hover:bg-[var(--surface-muted)]"
                    style={{
                      background: isActive ? "var(--surface-muted)" : "transparent",
                      color: isActive ? "var(--ink)" : "var(--ink-muted)",
                      fontWeight: isActive ? 500 : 400,
                    }}
                  >
                    {isActive && (
                      <span
                        className="absolute left-0 top-2 bottom-2 w-0.5 rounded-r"
                        style={{ background: "var(--accent)" }}
                      />
                    )}
                    <button
                      type="button"
                      onClick={() => setActiveId(c.id)}
                      className="min-w-0 flex-1 truncate text-left"
                    >
                      {c.title}
                    </button>
                    <button
                      type="button"
                      onClick={() => void onDeleteConv(c.id)}
                      aria-label={t.deleteLabel}
                      className="rounded p-0.5 opacity-0 transition hover:text-[var(--danger)] group-hover:opacity-100"
                      style={{ color: "var(--ink-muted)" }}
                    >
                      <IconTrash className="h-3.5 w-3.5" />
                    </button>
                  </div>
                );
              })
            )}
          </nav>

          <div
            className="mt-3 space-y-2.5 border-t pt-3 text-xs"
            style={{ borderColor: "var(--border)" }}
          >
            <div className="grid grid-cols-1 gap-0.5">
              <Link
                href="/kb"
                className="rounded-lg px-2 py-1.5 transition hover:bg-[var(--surface-muted)] hover:text-[var(--ink)]"
                style={{ color: "var(--ink-muted)" }}
              >
                Knowledge Base
              </Link>
              <Link
                href="/usage"
                className="rounded-lg px-2 py-1.5 transition hover:bg-[var(--surface-muted)] hover:text-[var(--ink)]"
                style={{ color: "var(--ink-muted)" }}
              >
                {t.usageLink}
              </Link>
              <Link
                href="/keys"
                className="rounded-lg px-2 py-1.5 transition hover:bg-[var(--surface-muted)] hover:text-[var(--ink)]"
                style={{ color: "var(--ink-muted)" }}
              >
                {t.keysLink}
              </Link>
              <Link
                href="/my-models"
                className="rounded-lg px-2 py-1.5 transition hover:bg-[var(--surface-muted)] hover:text-[var(--ink)]"
                style={{ color: "var(--ink-muted)" }}
              >
                API Saya
              </Link>
              {user.role === "admin" && (
                <Link href="/qa" className="rounded-lg px-2 py-1.5 transition hover:bg-[var(--surface-muted)] hover:text-[var(--ink)]" style={{ color: "var(--ink-muted)" }}>
                  QA Workspace
                </Link>
              )}
              {user.role === "admin" && (
                <Link href="/security" className="rounded-lg px-2 py-1.5 transition hover:bg-[var(--surface-muted)] hover:text-[var(--ink)]" style={{ color: "var(--ink-muted)" }}>
                  Security Workspace
                </Link>
              )}
              {user.role === "admin" && (
                <Link
                  href="/admin"
                  className="rounded-[var(--radius-sm)] px-2 py-1.5 font-medium transition hover:bg-[var(--surface-muted)]"
                  style={{
                    borderColor: "var(--border)",
                    background: "transparent",
                    color: "var(--ink-muted)",
                  }}
                >
                  {t.adminLink}
                </Link>
              )}
            </div>
            <div
              className="flex items-center justify-between gap-2 border-t pt-2.5 px-1"
              style={{ borderColor: "var(--border)" }}
            >
              <div className="flex min-w-0 items-center gap-2">
                <span
                  className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md border font-mono text-[11px] font-semibold uppercase"
                  style={{
                    background: "var(--surface)",
                    borderColor: "var(--border-strong)",
                    color: "var(--ink)",
                  }}
                >
                  {user.display_name.slice(0, 1)}
                </span>
                <span className="truncate font-medium">{user.display_name}</span>
              </div>
              <button
                type="button"
                onClick={onLogout}
                className="text-[11px] transition hover:text-[var(--danger)]"
                style={{ color: "var(--ink-muted)" }}
              >
                {t.logout}
              </button>
            </div>
          </div>
        </aside>
      )}

      <main className="flex-1 overflow-hidden">
        {activeId ? (
          <ChatPanel
            convId={activeId}
            convTitle={activeConv?.title ?? t.newChat}
            csrf={csrf}
            models={models}
            kbCollections={kbCollections}
            selectedModel={selectedModel}
            onSelectModel={setSelectedModel}
            onActivity={() => void loadConvs(query)}
            onToggleSidebar={() => setSidebarOpen((v) => !v)}
            t={t}
          />
        ) : (
          <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-sm">
            <HarnessMark className="h-10 w-10" />
            <p style={{ color: "var(--ink-muted)" }}>{t.selectChatPrompt}</p>
            <button
              type="button"
              onClick={onNewChat}
              className="rounded-xl px-4 py-2 text-xs font-semibold"
              style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
            >
              + {t.newChat}
            </button>
          </div>
        )}
      </main>
    </div>
  );
}
