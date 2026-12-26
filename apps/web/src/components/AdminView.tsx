"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";

import { AdminEvalsTab } from "@/components/AdminEvalsTab";
import { AdminMcpTab } from "@/components/AdminMcpTab";
import { AdminProvidersTab } from "@/components/AdminProvidersTab";
import { HarnessMark, IconTrash } from "@/components/Icons";
import {
  AdminGuardSettings,
  AdminMcpServer,
  AdminModel,
  AdminOptimizerSettings,
  AdminProvider,
  AdminRouterSettings,
  AdminToolFlags,
  AdminUsage,
  AdminUser,
  EvalRunItem,
  EvalSuiteItem,
  GuardIncidentSummary,
} from "@/lib/admin";
import { AuthResponse, apiFetch } from "@/lib/api";
import { Locale, getMessages } from "@/lib/i18n";
import { applyTheme, readInitialTheme } from "@/lib/theme";
import { formatUsd } from "@/lib/usage";

export function AdminView() {
  const [tab, setTab] = useState<
    "providers" | "models" | "mcp" | "evals" | "users" | "tools" | "usage"
  >("providers");
  const [csrf, setCsrf] = useState("");
  const [locale, setLocale] = useState<Locale>("id");
  const [providers, setProviders] = useState<AdminProvider[]>([]);
  const [mcpServers, setMcpServers] = useState<AdminMcpServer[]>([]);
  const [evalSuites, setEvalSuites] = useState<EvalSuiteItem[]>([]);
  const [evalRuns, setEvalRuns] = useState<EvalRunItem[]>([]);
  const [optimizer, setOptimizer] = useState<AdminOptimizerSettings>({
    compress_context: true,
    response_cache: true,
    semantic_cache: true,
    tool_cache: true,
    cache_ttl_sec: 600,
    stats: {
      entries: 0,
      hits: 0,
      misses: 0,
      tokens_saved_cache: 0,
      tokens_saved_compression: 0,
      provider_cached_tokens: 0,
      semantic_hits: 0,
      semantic_entries: 0,
      tool_cache_hits: 0,
      tool_cache_entries: 0,
    },
  });
  const [routerCfg, setRouterCfg] = useState<AdminRouterSettings>({
    fast_model: "",
    code_model: "",
    reasoning_model: "",
    vision_model: "",
    fallback_models: [],
  });
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [models, setModels] = useState<AdminModel[]>([]);
  const [tools, setTools] = useState<AdminToolFlags>({
    calculator: false,
    web_fetch: false,
    web_search: false,
  });
  const [guard, setGuard] = useState<AdminGuardSettings>({
    redact_secrets: true,
    redact_pii_id: true,
    injection_mode: "warn",
    output_filter: true,
    custom_blocklist: "",
    cooldown_threshold: 5,
    cooldown_sec: 60,
  });
  const [blocklistDraft, setBlocklistDraft] = useState("");
  const [incidents, setIncidents] = useState<GuardIncidentSummary | null>(null);
  const [usage, setUsage] = useState<AdminUsage | null>(null);
  const [mId, setMId] = useState("");
  const [mName, setMName] = useState("");
  const [mGroup, setMGroup] = useState("");
  const [mUrl, setMUrl] = useState("http://127.0.0.1:11434/v1");
  const [mKey, setMKey] = useState("");
  const [mCtx, setMCtx] = useState(16384);
  const [mTools, setMTools] = useState(true);
  const [discovered, setDiscovered] = useState<string[]>([]);
  const [selectedDiscovered, setSelectedDiscovered] = useState<Set<string>>(new Set());
  const [discovering, setDiscovering] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const t = getMessages(locale);

  useEffect(() => {
    applyTheme(readInitialTheme());
  }, []);

  const loadAll = useCallback(async () => {
    const [p, u, m, g, tf, gs, inc, mc, opt, rt, es, er] = await Promise.all([
      apiFetch<AdminProvider[]>("/admin/providers"),
      apiFetch<AdminUser[]>("/admin/users"),
      apiFetch<AdminModel[]>("/admin/models"),
      apiFetch<AdminUsage>("/admin/usage"),
      apiFetch<AdminToolFlags>("/admin/tools"),
      apiFetch<AdminGuardSettings>("/admin/guard"),
      apiFetch<GuardIncidentSummary>("/admin/guard/incidents"),
      apiFetch<AdminMcpServer[]>("/admin/mcp-servers"),
      apiFetch<AdminOptimizerSettings>("/admin/optimizer"),
      apiFetch<AdminRouterSettings>("/admin/router"),
      apiFetch<EvalSuiteItem[]>("/admin/evals/suites"),
      apiFetch<EvalRunItem[]>("/admin/evals/runs"),
    ]);
    setProviders(p);
    setUsers(u);
    setModels(m);
    setUsage(g);
    setTools(tf);
    setGuard(gs);
    setBlocklistDraft(gs.custom_blocklist);
    setIncidents(inc);
    setMcpServers(mc);
    setOptimizer(opt);
    setRouterCfg(rt);
    setEvalSuites(es);
    setEvalRuns(er);
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const me = await apiFetch<AuthResponse>("/auth/me");
        if (!active) return;
        setCsrf(me.csrf_token);
        setLocale(me.user.locale);
        await loadAll();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Forbidden");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [loadAll]);

  function guessGroup(modelId: string): string {
    const tail = (modelId.toLowerCase().split("/").pop() ?? modelId.toLowerCase()).trim();
    const map: Array<[string, string]> = [
      ["deepseek", "Model DeepSeek"],
      ["glm", "Model GLM"],
      ["kimi", "Model Kimi"],
      ["mimo", "Model Mimo"],
      ["qwen", "Model Qwen"],
      ["llama", "Model Llama"],
      ["claude", "Model Claude"],
      ["gemini", "Model Gemini"],
      ["gemma", "Model Gemma"],
      ["mistral", "Model Mistral"],
      ["gpt", "Model OpenAI"],
    ];
    for (const [prefix, label] of map) {
      if (tail === prefix || new RegExp(`^${prefix}(?:[-_:.\\d]|$)`).test(tail)) {
        return label;
      }
    }
    const first = tail.split(/[:_\-.]+/)[0] ?? "";
    return first ? `Model ${first.charAt(0).toUpperCase()}${first.slice(1)}` : "Model Lainnya";
  }

  async function onDiscover() {
    setDiscovering(true);
    setError(null);
    try {
      const res = await apiFetch<{ models: string[] }>("/admin/models/discover", {
        method: "POST",
        csrfToken: csrf,
        body: JSON.stringify({ base_url: mUrl.trim(), api_key: mKey.trim() }),
      });
      setDiscovered(res.models);
      setSelectedDiscovered(new Set());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Discover failed");
    } finally {
      setDiscovering(false);
    }
  }

  function toggleDiscovered(id: string) {
    setSelectedDiscovered((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleDiscoveredGroup(ids: string[]) {
    const allIn = ids.every((id) => selectedDiscovered.has(id));
    setSelectedDiscovered((prev) => {
      const next = new Set(prev);
      for (const id of ids) {
        if (allIn) next.delete(id);
        else next.add(id);
      }
      return next;
    });
  }

  async function onAddModel(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const batchIds = Array.from(selectedDiscovered);
      if (batchIds.length > 0) {
        await apiFetch<AdminModel[]>("/admin/models/batch", {
          method: "POST",
          csrfToken: csrf,
          body: JSON.stringify({
            base_url: mUrl.trim(),
            api_key: mKey.trim(),
            group_name: mGroup.trim(),
            models: batchIds.map((id) => ({
              id,
              display_name: id,
              group_name: mGroup.trim() || guessGroup(id),
              context_limit: mCtx,
              max_output: Math.min(4096, Math.max(1024, Math.floor(mCtx / 4))),
              supports_tools: mTools,
            })),
          }),
        });
      } else {
        await apiFetch<AdminModel>("/admin/models", {
          method: "POST",
          csrfToken: csrf,
          body: JSON.stringify({
            id: mId.trim(),
            display_name: mName.trim() || mId.trim(),
            base_url: mUrl.trim(),
            api_key: mKey.trim(),
            context_limit: mCtx,
            supports_tools: mTools,
          }),
        });
      }
      setMId("");
      setMName("");
      setMGroup("");
      setSelectedDiscovered(new Set());
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save model");
    }
  }

  async function onToggleModel(m: AdminModel) {
    await apiFetch<AdminModel>(`/admin/models/${encodeURIComponent(m.id)}`, {
      method: "PATCH",
      csrfToken: csrf,
      body: JSON.stringify({ enabled: !m.enabled }),
    });
    await loadAll();
  }

  async function onDeleteModel(m: AdminModel) {
    await apiFetch<void>(`/admin/models/${encodeURIComponent(m.id)}`, {
      method: "DELETE",
      csrfToken: csrf,
    });
    await loadAll();
  }

  async function onPatchModelPrice(
    m: AdminModel,
    field: "price_input_per_1m" | "price_cached_per_1m" | "price_output_per_1m",
    val: number,
  ) {
    if (Number.isNaN(val) || val < 0 || val === (m[field] ?? 0)) return;
    await apiFetch<AdminModel>(`/admin/models/${encodeURIComponent(m.id)}`, {
      method: "PATCH",
      csrfToken: csrf,
      body: JSON.stringify({ [field]: val }),
    });
    await loadAll();
  }

  async function onPatchModelConcurrency(m: AdminModel, val: number) {
    const clean = Math.max(1, Math.min(100, Math.round(val)));
    if (Number.isNaN(val) || clean === m.concurrency_limit) return;
    await apiFetch<AdminModel>(`/admin/models/${encodeURIComponent(m.id)}`, {
      method: "PATCH",
      csrfToken: csrf,
      body: JSON.stringify({ concurrency_limit: clean }),
    });
    await loadAll();
  }

  async function onPatchUserTokenLimit(u: AdminUser, val: number) {
    if (!Number.isInteger(val) || val < 1 || val > 50_000_000 || val === u.daily_token_quota) return;
    try {
      await apiFetch<AdminUser>(`/admin/users/${u.id}`, {
        method: "PATCH",
        csrfToken: csrf,
        body: JSON.stringify({ daily_token_quota: val }),
      });
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal memperbarui kuota token");
    }
  }

  async function onPatchUserCostLimit(u: AdminUser, val: number) {
    if (Number.isNaN(val) || val < 0 || val === (u.daily_cost_limit_usd ?? 0)) return;
    await apiFetch<AdminUser>(`/admin/users/${u.id}`, {
      method: "PATCH",
      csrfToken: csrf,
      body: JSON.stringify({ daily_cost_limit_usd: val }),
    });
    await loadAll();
  }

  async function onToggleUser(u: AdminUser) {
    await apiFetch<AdminUser>(`/admin/users/${u.id}`, {
      method: "PATCH",
      csrfToken: csrf,
      body: JSON.stringify({ is_active: !u.is_active }),
    });
    await loadAll();
  }

  async function onToggleTool(key: keyof AdminToolFlags) {
    const updated = await apiFetch<AdminToolFlags>("/admin/tools", {
      method: "PATCH",
      csrfToken: csrf,
      body: JSON.stringify({ [key]: !tools[key] }),
    });
    setTools(updated);
  }

  async function onUpdateGuard(patch: Partial<AdminGuardSettings>) {
    const updated = await apiFetch<AdminGuardSettings>("/admin/guard", {
      method: "PATCH",
      csrfToken: csrf,
      body: JSON.stringify(patch),
    });
    setGuard(updated);
  }

  if (loading) {
    return (
      <main className="mx-auto max-w-4xl p-8 text-sm" style={{ color: "var(--ink-muted)" }}>
        {t.loading}
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-4xl space-y-6 px-5 py-8">
      <header
        className="flex items-center justify-between border-b pb-4"
        style={{ borderColor: "var(--border)" }}
      >
        <div className="flex items-center gap-2.5">
          <HarnessMark className="h-7 w-7" />
          <h1 className="text-lg font-semibold tracking-tight">{t.adminTitle}</h1>
        </div>
        <Link
          href="/"
          className="rounded-xl border px-3 py-1.5 text-xs font-medium transition hover:bg-[var(--surface-muted)]"
          style={{ borderColor: "var(--border)", color: "var(--accent)" }}
        >
          {t.backToChat}
        </Link>
      </header>

      {error && (
        <div
          className="rounded-xl border px-4 py-3 text-sm"
          style={{ background: "var(--danger-soft)", borderColor: "var(--danger)", color: "var(--danger)" }}
        >
          {error}
        </div>
      )}

      <div className="flex flex-wrap gap-2 text-xs">
        {(["providers", "models", "mcp", "evals", "users", "tools", "usage"] as const).map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className="rounded-full border px-4 py-1.5 font-medium transition"
            style={{
              borderColor: tab === key ? "var(--accent)" : "var(--border)",
              background: tab === key ? "var(--accent)" : "var(--surface)",
              color: tab === key ? "var(--accent-ink)" : "var(--ink-muted)",
            }}
          >
            {key === "providers"
              ? t.providersTab
              : key === "models"
                ? t.modelsTab
                : key === "mcp"
                  ? "MCP & Cache"
                  : key === "evals"
                    ? "Eval & QA"
                    : key === "users"
                      ? t.usersTab
                      : key === "tools"
                        ? t.toolsTab
                        : t.usageTab}
          </button>
        ))}
      </div>

      {tab === "providers" && (
        <AdminProvidersTab
          csrf={csrf}
          providers={providers}
          onChanged={loadAll}
          onError={setError}
          t={t}
        />
      )}

      {tab === "mcp" && (
        <AdminMcpTab
          csrf={csrf}
          servers={mcpServers}
          optimizer={optimizer}
          routerCfg={routerCfg}
          models={models}
          onChanged={loadAll}
          onError={setError}
        />
      )}

      {tab === "evals" && (
        <AdminEvalsTab
          csrf={csrf}
          models={models}
          suites={evalSuites}
          runs={evalRuns}
          onChanged={loadAll}
          onError={setError}
        />
      )}

      {tab === "models" && (
        <section className="space-y-4">
          <form
            onSubmit={onAddModel}
            className="grid gap-3 rounded-2xl border p-5 text-xs sm:grid-cols-2"
            style={{
              background: "var(--surface)",
              borderColor: "var(--border)",
              boxShadow: "var(--shadow-composer)",
            }}
          >
            <input
              required
              value={mUrl}
              onChange={(e) => setMUrl(e.target.value)}
              placeholder="Base URL (e.g. https://.../v1)"
              className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
              style={{ background: "var(--bg)", borderColor: "var(--border)" }}
            />
            <div className="flex gap-2">
              <input
                type="password"
                value={mKey}
                onChange={(e) => setMKey(e.target.value)}
                placeholder="API Key (optional)"
                className="flex-1 rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
                style={{ background: "var(--bg)", borderColor: "var(--border)" }}
              />
              <button
                type="button"
                disabled={discovering}
                onClick={() => void onDiscover()}
                className="shrink-0 rounded-xl border px-3 py-2 font-medium transition hover:border-[var(--accent)]"
                style={{ background: "var(--surface-muted)", borderColor: "var(--border)", color: "var(--accent)" }}
              >
                {discovering ? "..." : t.discoverModels}
              </button>
            </div>

            {discovered.length > 0 && (
              <div className="space-y-2.5 sm:col-span-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span style={{ color: "var(--ink-muted)" }}>
                    Pilih satu atau beberapa model sekaligus ({selectedDiscovered.size} dipilih):
                  </span>
                  <input
                    value={mGroup}
                    onChange={(e) => setMGroup(e.target.value)}
                    placeholder="Nama grup kustom (opsional, mis. Model DeepSeek)"
                    className="w-72 rounded-xl border px-3 py-1.5 outline-none focus:border-[var(--accent)]"
                    style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                  />
                </div>
                {Object.entries(
                  discovered.reduce<Record<string, string[]>>((acc, id) => {
                    const grp = guessGroup(id);
                    (acc[grp] ??= []).push(id);
                    return acc;
                  }, {}),
                ).map(([grp, ids]) => {
                  const allIn = ids.every((id) => selectedDiscovered.has(id));
                  return (
                    <div
                      key={grp}
                      className="space-y-1.5 rounded-xl border p-2.5"
                      style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold">
                          {grp} <span className="font-normal" style={{ color: "var(--ink-muted)" }}>({ids.length})</span>
                        </span>
                        <button
                          type="button"
                          onClick={() => toggleDiscoveredGroup(ids)}
                          className="text-[11px] font-medium hover:underline"
                          style={{ color: "var(--accent)" }}
                        >
                          {allIn ? "Batal pilih grup" : "Pilih semua grup"}
                        </button>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {ids.map((id) => {
                          const active = selectedDiscovered.has(id);
                          return (
                            <button
                              key={id}
                              type="button"
                              onClick={() => toggleDiscovered(id)}
                              className="rounded-full border px-2.5 py-1 font-mono text-[11px] transition hover:border-[var(--accent)]"
                              style={{
                                background: active ? "var(--accent-soft)" : "var(--surface)",
                                borderColor: active ? "var(--accent)" : "var(--border)",
                                color: active ? "var(--accent)" : "var(--ink)",
                              }}
                            >
                              {active ? "✓ " : ""}
                              {id}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {selectedDiscovered.size === 0 && (
              <>
                <input
                  required
                  value={mId}
                  onChange={(e) => setMId(e.target.value)}
                  placeholder="Model ID exact (e.g. qwen3-coder:30b)"
                  className="rounded-xl border px-3 py-2 font-mono outline-none focus:border-[var(--accent)]"
                  style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                />
                <input
                  required
                  value={mName}
                  onChange={(e) => setMName(e.target.value)}
                  placeholder="Display name (e.g. Qwen3 Coder 30B)"
                  className="rounded-xl border px-3 py-2 outline-none focus:border-[var(--accent)]"
                  style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                />
              </>
            )}
            <div className="flex items-center gap-3 sm:col-span-2">
              <label className="flex items-center gap-2">
                <span style={{ color: "var(--ink-muted)" }}>Context</span>
                <input
                  type="number"
                  min={512}
                  value={mCtx}
                  onChange={(e) => setMCtx(Number(e.target.value) || 8192)}
                  className="w-24 rounded-xl border px-2.5 py-1.5 font-mono"
                  style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                />
              </label>
              <label className="flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={mTools}
                  onChange={(e) => setMTools(e.target.checked)}
                />
                <span>Tools</span>
              </label>
              <button
                type="submit"
                className="ml-auto rounded-xl px-5 py-2 font-semibold transition hover:opacity-90"
                style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
              >
                {selectedDiscovered.size > 0
                  ? `Tambah ${selectedDiscovered.size} Model Terpilih`
                  : t.addModel}
              </button>
            </div>
          </form>

          <ul className="space-y-2.5 text-xs">
            {models.map((m) => (
              <li
                key={m.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border p-4"
                style={{ background: "var(--surface)", borderColor: "var(--border)" }}
              >
                <div>
                  <p className="text-sm font-semibold">
                    {m.display_name}{" "}
                    <span className="font-mono text-xs font-normal" style={{ color: "var(--ink-muted)" }}>
                      ({m.id})
                    </span>
                  </p>
                  <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
                    {m.base_url} · ctx {m.context_limit} · conc {m.concurrency_limit}
                    {m.supports_tools ? " · tools" : ""}
                  </p>
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px]" style={{ color: "var(--ink-muted)" }}>
                    <label className="inline-flex items-center gap-1" title="Jumlah request paralel bersamaan sebelum masuk antrean">
                      <span>conc</span>
                      <input
                        type="number"
                        step="1"
                        min="1"
                        max="100"
                        defaultValue={m.concurrency_limit}
                        onBlur={(e) => void onPatchModelConcurrency(m, Number(e.target.value))}
                        className="w-14 rounded border px-1.5 py-0.5 font-mono"
                        style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                      />
                    </label>
                    <label className="inline-flex items-center gap-1">
                      <span>$/1M in</span>
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        defaultValue={m.price_input_per_1m ?? 0}
                        onBlur={(e) => void onPatchModelPrice(m, "price_input_per_1m", Number(e.target.value))}
                        className="w-16 rounded border px-1.5 py-0.5 font-mono"
                        style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                      />
                    </label>
                    <label className="inline-flex items-center gap-1">
                      <span>cached</span>
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        defaultValue={m.price_cached_per_1m ?? 0}
                        onBlur={(e) => void onPatchModelPrice(m, "price_cached_per_1m", Number(e.target.value))}
                        className="w-16 rounded border px-1.5 py-0.5 font-mono"
                        style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                      />
                    </label>
                    <label className="inline-flex items-center gap-1">
                      <span>out</span>
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        defaultValue={m.price_output_per_1m ?? 0}
                        onBlur={(e) => void onPatchModelPrice(m, "price_output_per_1m", Number(e.target.value))}
                        className="w-16 rounded border px-1.5 py-0.5 font-mono"
                        style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                      />
                    </label>
                  </div>
                  {((m.price_input_per_1m ?? 0) <= 0 || (m.price_output_per_1m ?? 0) <= 0) && (
                    <p className="mt-2 text-[11px]" style={{ color: "var(--ink-muted)" }}>
                      {locale === "id" ? "Harga input/output belum dapat diverifikasi. API dengan limit USD memerlukan kedua harga > 0." : "Input/output pricing is unverified. A USD-limited API requires both prices > 0."}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-3">
                  <button
                    type="button"
                    onClick={() => void onToggleModel(m)}
                    className="rounded-lg border px-3 py-1 font-medium"
                    style={{
                      borderColor: "var(--border)",
                      color: m.enabled ? "var(--ink-muted)" : "var(--ok)",
                    }}
                  >
                    {m.enabled ? t.disable : t.enable}
                  </button>
                  <button
                    type="button"
                    onClick={() => void onDeleteModel(m)}
                    aria-label={t.deleteLabel}
                    className="rounded-lg p-1.5 transition hover:bg-[var(--danger-soft)]"
                    style={{ color: "var(--danger)" }}
                  >
                    <IconTrash className="h-4 w-4" />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {tab === "users" && (
        <ul className="space-y-2.5 text-xs">
          {users.map((u) => (
            <li
              key={u.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border p-4"
              style={{ background: "var(--surface)", borderColor: "var(--border)" }}
            >
              <div>
                <p className="text-sm font-medium">
                  {u.display_name} ({u.email}) · <span className="uppercase">{u.role}</span>
                </p>
                <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
                  {u.today_tokens_used.toLocaleString()} / {u.daily_token_quota.toLocaleString()} tok · {u.rate_limit_rpm} rpm
                </p>
                <label
                  className="mt-1.5 inline-flex items-center gap-1.5 text-[11px]"
                  style={{ color: "var(--ink-muted)" }}
                >
                  <span>Limit token harian</span>
                  <input
                    type="number" step="1000" min="1" max="50000000"
                    defaultValue={u.daily_token_quota}
                    onBlur={(e) => void onPatchUserTokenLimit(u, Number(e.target.value))}
                    className="w-24 rounded border px-1.5 py-0.5 font-mono"
                    style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                  />
                </label>
                <label className="mt-1.5 flex items-center gap-1.5 text-[11px]" style={{ color: "var(--ink-muted)" }}>
                  <span>{locale === "id" ? "Limit estimasi USD (0 = token saja)" : "Estimated USD limit (0 = token only)"}</span>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    defaultValue={u.daily_cost_limit_usd ?? 0}
                    onBlur={(e) => void onPatchUserCostLimit(u, Number(e.target.value))}
                    className="w-20 rounded border px-1.5 py-0.5 font-mono"
                    style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                  />
                </label>
              </div>
              <button
                type="button"
                onClick={() => void onToggleUser(u)}
                className="rounded-lg border px-3 py-1 font-medium"
                style={{
                  borderColor: "var(--border)",
                  color: u.is_active ? "var(--danger)" : "var(--ok)",
                }}
              >
                {u.is_active ? t.disable : t.enable}
              </button>
            </li>
          ))}
        </ul>
      )}

      {tab === "tools" && (
        <div className="space-y-6">
          <ul className="space-y-2.5 text-xs">
            {(
              [
                ["calculator", t.toolCalculator],
                ["web_fetch", t.toolWebFetch],
                ["web_search", t.toolWebSearch],
              ] as const
            ).map(([key, label]) => (
              <li
                key={key}
                className="flex items-center justify-between rounded-2xl border p-4"
                style={{ background: "var(--surface)", borderColor: "var(--border)" }}
              >
                <span className="text-sm font-medium">{label}</span>
                <button
                  type="button"
                  onClick={() => void onToggleTool(key)}
                  className="rounded-lg border px-3 py-1 font-medium"
                  style={{
                    borderColor: "var(--border)",
                    color: tools[key] ? "var(--danger)" : "var(--ok)",
                  }}
                >
                  {tools[key] ? t.disable : t.enable}
                </button>
              </li>
            ))}
          </ul>

          <section
            className="space-y-3 rounded-2xl border p-5 text-xs"
            style={{ background: "var(--surface)", borderColor: "var(--border)" }}
          >
            <div>
              <h2 className="text-sm font-semibold">Advanced AI Guard</h2>
              <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
                Berlaku otomatis untuk chat web, `/v1/chat/completions`, Knowledge Base, dan API mandiri `POST /v1/guard/check`.
              </p>
            </div>
            <div className="flex items-center justify-between border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <span className="font-medium">Sensor rahasia &amp; kartu (API key, JWT, private key, Luhn card)</span>
              <button
                type="button"
                onClick={() => void onUpdateGuard({ redact_secrets: !guard.redact_secrets })}
                className="rounded-lg border px-3 py-1 font-medium"
                style={{ borderColor: "var(--border)", color: guard.redact_secrets ? "var(--ok)" : "var(--ink-muted)" }}
              >
                {guard.redact_secrets ? "ON" : "OFF"}
              </button>
            </div>
            <div className="flex items-center justify-between border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <span className="font-medium">Sensor PII Indonesia (NIK KTP 16 digit, NPWP, Nomor HP)</span>
              <button
                type="button"
                onClick={() => void onUpdateGuard({ redact_pii_id: !guard.redact_pii_id })}
                className="rounded-lg border px-3 py-1 font-medium"
                style={{ borderColor: "var(--border)", color: guard.redact_pii_id ? "var(--ok)" : "var(--ink-muted)" }}
              >
                {guard.redact_pii_id ? "ON" : "OFF"}
              </button>
            </div>
            <div className="flex items-center justify-between border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <span className="font-medium">Deteksi Prompt Injection (ID &amp; EN)</span>
              <select
                value={guard.injection_mode}
                onChange={(e) =>
                  void onUpdateGuard({
                    injection_mode: e.target.value as AdminGuardSettings["injection_mode"],
                  })
                }
                className="rounded-lg border px-2.5 py-1 font-medium"
                style={{ background: "var(--bg)", borderColor: "var(--border)" }}
              >
                <option value="off">Off</option>
                <option value="warn">Warn (peringatan)</option>
                <option value="block">Block (tolak otomatis)</option>
              </select>
            </div>
            <div className="flex items-center justify-between border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <span className="font-medium">Filter Output (cegah bocornya secret &amp; system prompt)</span>
              <button
                type="button"
                onClick={() => void onUpdateGuard({ output_filter: !guard.output_filter })}
                className="rounded-lg border px-3 py-1 font-medium"
                style={{ borderColor: "var(--border)", color: guard.output_filter ? "var(--ok)" : "var(--ink-muted)" }}
              >
                {guard.output_filter ? "ON" : "OFF"}
              </button>
            </div>
            <div
              className="flex flex-wrap items-center justify-between gap-2 border-t pt-3"
              style={{ borderColor: "var(--border)" }}
            >
              <span className="font-medium">Cooldown Prompt Injection Berulang (0 = nonaktif)</span>
              <div className="flex items-center gap-2">
                <label className="inline-flex items-center gap-1" style={{ color: "var(--ink-muted)" }}>
                  <span>Batas</span>
                  <input
                    type="number"
                    min={0}
                    max={50}
                    defaultValue={guard.cooldown_threshold}
                    onBlur={(e) => {
                      const val = Number(e.target.value);
                      if (!Number.isNaN(val) && val !== guard.cooldown_threshold) {
                        void onUpdateGuard({ cooldown_threshold: val });
                      }
                    }}
                    className="w-16 rounded-lg border px-2 py-1 font-mono"
                    style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                  />
                </label>
                <label className="inline-flex items-center gap-1" style={{ color: "var(--ink-muted)" }}>
                  <span>Durasi (dtk)</span>
                  <input
                    type="number"
                    min={10}
                    max={3600}
                    defaultValue={guard.cooldown_sec}
                    onBlur={(e) => {
                      const val = Number(e.target.value);
                      if (!Number.isNaN(val) && val >= 10 && val !== guard.cooldown_sec) {
                        void onUpdateGuard({ cooldown_sec: val });
                      }
                    }}
                    className="w-20 rounded-lg border px-2 py-1 font-mono"
                    style={{ background: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
                  />
                </label>
              </div>
            </div>
            <div className="space-y-2 border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <span className="block font-medium">
                Custom Blocklist (kata/frasa terlarang, pisahkan koma atau baris baru)
              </span>
              <textarea
                rows={2}
                value={blocklistDraft}
                onChange={(e) => setBlocklistDraft(e.target.value)}
                placeholder="mis. rahasia_perusahaan, kode_internal_xyz"
                className="w-full rounded-xl border px-3 py-2 font-mono outline-none focus:border-[var(--accent)]"
                style={{ background: "var(--bg)", borderColor: "var(--border)" }}
              />
              <button
                type="button"
                onClick={() => void onUpdateGuard({ custom_blocklist: blocklistDraft })}
                className="rounded-xl px-4 py-1.5 font-semibold transition hover:opacity-90"
                style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
              >
                Simpan Blocklist
              </button>
            </div>
          </section>

          {incidents && (
            <section
              className="space-y-3 rounded-2xl border p-5 text-xs"
              style={{ background: "var(--surface)", borderColor: "var(--border)" }}
            >
              <div>
                <h2 className="text-sm font-semibold">Log Insiden AI Guard (Metadata Saja — Privasi Terjaga)</h2>
                <p className="mt-0.5" style={{ color: "var(--ink-muted)" }}>
                  Mencatat kategori &amp; aturan terpicu tanpa pernah menyimpan isi prompt atau rahasia mentah.
                </p>
              </div>
              <div className="grid gap-2 sm:grid-cols-4">
                {[
                  ["Total Insiden", String(incidents.total)],
                  ["Diblokir / Cooldown", String(incidents.blocked)],
                  ["Disensor (Redact)", String(incidents.redacted)],
                  ["Peringatan (Warn)", String(incidents.warned)],
                ].map(([label, val]) => (
                  <div
                    key={label}
                    className="rounded-xl border px-3 py-2"
                    style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                  >
                    <p className="text-[11px]" style={{ color: "var(--ink-muted)" }}>{label}</p>
                    <p className="mt-0.5 font-mono text-sm font-semibold">{val}</p>
                  </div>
                ))}
              </div>
              {incidents.recent.length > 0 && (
                <ul className="divide-y" style={{ borderColor: "var(--border)" }}>
                  {incidents.recent.slice(0, 15).map((inc) => (
                    <li key={inc.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                      <div className="flex flex-wrap items-center gap-2 font-mono">
                        <span
                          className="rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase"
                          style={{
                            background: inc.action === "block" || inc.action === "cooldown"
                              ? "var(--danger-soft)"
                              : "var(--surface-muted)",
                            color: inc.action === "block" || inc.action === "cooldown"
                              ? "var(--danger)"
                              : "var(--accent)",
                          }}
                        >
                          {inc.action}
                        </span>
                        <span>{inc.rules}</span>
                        <span style={{ color: "var(--ink-muted)" }}>({inc.source}/{inc.direction})</span>
                      </div>
                      <span style={{ color: "var(--ink-muted)" }}>
                        {new Date(inc.created_at).toLocaleString()}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
        </div>
      )}

      {tab === "usage" && usage && (
        <section
          className="space-y-4 rounded-2xl border p-5 text-sm"
          style={{ background: "var(--surface)", borderColor: "var(--border)" }}
        >
          <p className="font-medium">
            Users: {usage.active_users}/{usage.total_users} · Requests: {usage.total_requests} ·
            Tokens: {usage.total_tokens_in.toLocaleString()} in /{" "}
            {usage.total_tokens_out.toLocaleString()} out
          </p>
          <div className="grid gap-2 text-xs sm:grid-cols-3">
            <div className="rounded-xl border px-3 py-2" style={{ background: "var(--bg)", borderColor: "var(--border)" }}>
              <span style={{ color: "var(--ink-muted)" }}>{locale === "id" ? "Biaya Tercatat (Estimasi)" : "Recorded Cost (Estimate)"}</span>
              <p className="mt-0.5 font-mono text-sm font-semibold">{formatUsd(usage.total_cost_usd)}</p>
            </div>
            <div className="rounded-xl border px-3 py-2" style={{ background: "var(--bg)", borderColor: "var(--border)" }}>
              <span style={{ color: "var(--ink-muted)" }}>Provider KV-Cache</span>
              <p className="mt-0.5 font-mono text-sm font-semibold" style={{ color: "var(--ok)" }}>
                {(usage.total_cached_tokens ?? 0).toLocaleString()} tok
              </p>
            </div>
            <div className="rounded-xl border px-3 py-2" style={{ background: "var(--bg)", borderColor: "var(--border)" }}>
              <span style={{ color: "var(--ink-muted)" }}>Total Token Dihemat</span>
              <p className="mt-0.5 font-mono text-sm font-semibold" style={{ color: "var(--ok)" }}>
                {(usage.total_tokens_saved ?? 0).toLocaleString()} tok
              </p>
            </div>
          </div>
          <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
            {locale === "id" ? "Estimasi berdasarkan harga model yang dikonfigurasi. $0 bukan bukti provider gratis; cocokkan dengan tagihan provider." : "Estimates use configured model rates. $0 is not proof of free provider usage; reconcile against provider invoices."}
          </p>
          {usage.by_model.length > 0 && (
            <div className="overflow-x-auto text-xs">
              <table className="w-full text-left">
                <thead>
                  <tr className="border-b" style={{ borderColor: "var(--border)", color: "var(--ink-muted)" }}>
                    <th className="py-1.5">Model</th>
                    <th className="py-1.5">Req</th>
                    <th className="py-1.5">In</th>
                    <th className="py-1.5">Cached</th>
                    <th className="py-1.5">Out</th>
                    <th className="py-1.5">Biaya</th>
                  </tr>
                </thead>
                <tbody>
                  {usage.by_model.map((m) => (
                    <tr key={m.model_id} className="border-b last:border-0" style={{ borderColor: "var(--border)" }}>
                      <td className="py-1.5 font-mono">{m.model_id}</td>
                      <td className="py-1.5">{m.requests}</td>
                      <td className="py-1.5">{m.tokens_in.toLocaleString()}</td>
                      <td className="py-1.5" style={{ color: "var(--ok)" }}>
                        {(m.cached_tokens ?? 0).toLocaleString()}
                      </td>
                      <td className="py-1.5">{m.tokens_out.toLocaleString()}</td>
                      <td className="py-1.5 font-mono">{formatUsd(m.cost_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </main>
  );
}
