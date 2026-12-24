"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";

import { ChatComposer, EffortLevel } from "@/components/ChatComposer";
import { ContextSeenCard } from "@/components/ContextSeenCard";
import {
  HarnessMark,
  IconCheck,
  IconCopy,
  IconEdit,
  IconRefresh,
  IconSidebar,
} from "@/components/Icons";
import { MarkdownView } from "@/components/MarkdownView";
import { apiFetch } from "@/lib/api";
import { ChatMeta, MessageItem, ModelPublic, streamSsePost } from "@/lib/chat";
import { FileItem, SeenFileRecord } from "@/lib/files";
import { Messages } from "@/lib/i18n";
import { KbCollection, KbSearchHit } from "@/lib/kb";

interface ChatPanelProps {
  convId: string;
  convTitle: string;
  csrf: string;
  models: ModelPublic[];
  kbCollections: KbCollection[];
  selectedModel: string;
  onSelectModel: (id: string) => void;
  onActivity: () => void;
  onToggleSidebar: () => void;
  t: Messages;
}

export function ChatPanel({
  convId,
  convTitle,
  csrf,
  models,
  kbCollections,
  selectedModel,
  onSelectModel,
  onActivity,
  onToggleSidebar,
  t,
}: ChatPanelProps) {
  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [input, setInput] = useState("");
  const [streamingText, setStreamingText] = useState("");
  const [reasoningText, setReasoningText] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [meta, setMeta] = useState<ChatMeta | null>(null);
  const [queuePos, setQueuePos] = useState<number>(0);
  const [attachedFiles, setAttachedFiles] = useState<FileItem[]>([]);
  const [seenFiles, setSeenFiles] = useState<SeenFileRecord[]>([]);
  const [ragSources, setRagSources] = useState<KbSearchHit[]>([]);
  const [selectedKb, setSelectedKb] = useState<string>("");
  const [agentMode, setAgentMode] = useState<boolean>(false);
  const [agentSteps, setAgentSteps] = useState<
    Array<{ step: string; title: string; status: string; latency_ms?: number }>
  >([]);
  const [activeTool, setActiveTool] = useState<string | null>(null);
  const [usedTools, setUsedTools] = useState<Array<{ server: string; tool: string }>>([]);
  const [elapsedSec, setElapsedSec] = useState<number>(0);
  const [effort, setEffort] = useState<EffortLevel>(() => {
    if (typeof window === "undefined") return "medium";
    const saved = window.localStorage.getItem("harness_effort");
    return saved === "low" || saved === "high" ? saved : "medium";
  });
  const [guardNotice, setGuardNotice] = useState<string | null>(null);

  function onSelectEffort(next: EffortLevel) {
    setEffort(next);
    if (typeof window !== "undefined") {
      window.localStorage.setItem("harness_effort", next);
    }
  }
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  const loadFiles = useCallback(async () => {
    const list = await apiFetch<FileItem[]>(`/conversations/${convId}/files`).catch(() => []);
    setAttachedFiles(list);
  }, [convId]);

  useEffect(() => {
    let active = true;
    setError(null);
    setMeta(null);
    setSeenFiles([]);
    setRagSources([]);
    setAgentSteps([]);
    setUsedTools([]);
    setGuardNotice(null);
    setReasoningText("");
    apiFetch<MessageItem[]>(`/conversations/${convId}/messages`)
      .then((rows) => active && setMessages(rows))
      .catch((e: unknown) => active && setError(e instanceof Error ? e.message : "Error"));
    void loadFiles();
    return () => {
      active = false;
      abortRef.current?.abort();
    };
  }, [convId, loadFiles]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, streamingText]);

  useEffect(() => {
    if (!streaming) {
      setElapsedSec(0);
      return;
    }
    const startedAt = Date.now();
    const timer = setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - startedAt) / 1000));
    }, 1000);
    return () => clearInterval(timer);
  }, [streaming]);

  async function runStream(path: string, body: Record<string, unknown>) {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setStreaming(true);
    setStreamingText("");
    setReasoningText("");
    setQueuePos(0);
    setActiveTool(null);
    setUsedTools([]);
    setSeenFiles([]);
    setRagSources([]);
    setAgentSteps([]);
    setGuardNotice(null);
    setError(null);
    let acc = "";
    let accReasoning = "";
    let gotError = false;
    try {
      await streamSsePost(path, body, {
        csrfToken: csrf,
        signal: ctrl.signal,
        onEvent(ev) {
          if (ev.event === "queued" && typeof ev.data.position === "number") {
            setQueuePos(ev.data.position);
          } else if (ev.event === "meta") {
            setQueuePos(0);
            setMeta((prev) => ({
              ...(prev ?? {}),
              ...(ev.data as unknown as ChatMeta),
            }));
          } else if (ev.event === "done") {
            setMeta((prev) =>
              prev
                ? {
                    ...prev,
                    cached_tokens:
                      typeof ev.data.cached_tokens === "number"
                        ? ev.data.cached_tokens
                        : prev.cached_tokens,
                    cost_usd:
                      typeof ev.data.cost_usd === "number" ? ev.data.cost_usd : prev.cost_usd,
                    cache_layer:
                      typeof ev.data.cache_layer === "string"
                        ? ev.data.cache_layer
                        : prev.cache_layer,
                  }
                : prev,
            );
          } else if (ev.event === "context_files" && Array.isArray(ev.data.files)) {
            setSeenFiles(ev.data.files as SeenFileRecord[]);
          } else if (ev.event === "rag_sources" && Array.isArray(ev.data.sources)) {
            setRagSources(ev.data.sources as KbSearchHit[]);
          } else if (ev.event === "agent_step" && typeof ev.data.step === "string") {
            const stepId = ev.data.step;
            const title = String(ev.data.title ?? stepId);
            const st = String(ev.data.status ?? "running");
            const lat = typeof ev.data.latency_ms === "number" ? ev.data.latency_ms : undefined;
            setAgentSteps((prev) => {
              const idx = prev.findIndex((item) => item.step === stepId);
              if (idx >= 0) {
                const copy = [...prev];
                copy[idx] = { step: stepId, title, status: st, latency_ms: lat };
                return copy;
              }
              return [...prev, { step: stepId, title, status: st, latency_ms: lat }];
            });
          } else if (ev.event === "guard" && Array.isArray(ev.data.findings)) {
            const rules = (ev.data.findings as Array<{ rule?: string }>)
              .map((f) => f.rule)
              .filter(Boolean)
              .join(", ");
            setGuardNotice(`AI Guard (${String(ev.data.action ?? "warn")}): ${rules}`);
          } else if (ev.event === "tool_call" && typeof ev.data.name === "string" && ev.data.name) {
            const clean = ev.data.name.includes("__")
              ? (ev.data.name.split("__").slice(-1)[0] ?? ev.data.name)
              : ev.data.name;
            setActiveTool(clean);
          } else if (ev.event === "tool_result") {
            setActiveTool(null);
            if (typeof ev.data.tool === "string" && typeof ev.data.server === "string") {
              const server = ev.data.server;
              const tool = ev.data.tool;
              setUsedTools((prev) =>
                prev.some((x) => x.server === server && x.tool === tool)
                  ? prev
                  : [...prev, { server, tool }],
              );
            }
            if (Array.isArray(ev.data.seen)) {
              setSeenFiles((prev) => [...prev, ...(ev.data.seen as SeenFileRecord[])]);
            }
          } else if (ev.event === "reasoning" && typeof ev.data.content === "string") {
            setQueuePos(0);
            accReasoning += ev.data.content;
            setReasoningText(accReasoning);
          } else if (ev.event === "delta" && typeof ev.data.content === "string") {
            setQueuePos(0);
            setActiveTool(null);
            acc += ev.data.content;
            setStreamingText(acc);
          } else if (ev.event === "error" && typeof ev.data.message === "string") {
            gotError = true;
            setError(ev.data.message);
          }
        },
      });
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        gotError = true;
        setError(err instanceof Error ? err.message : "Stream error");
      }
    } finally {
      setStreaming(false);
      setStreamingText("");
      setActiveTool(null);
      setQueuePos(0);
      const fresh = await apiFetch<MessageItem[]>(`/conversations/${convId}/messages`).catch(
        () => null,
      );
      let hasAssistantReply = false;
      if (fresh) {
        const lastIsAssistant = fresh.length > 0 && fresh[fresh.length - 1]?.role === "assistant";
        hasAssistantReply = lastIsAssistant;
        if (!lastIsAssistant && acc.trim()) {
          hasAssistantReply = true;
          setMessages([
            ...fresh,
            {
              id: `local-${Date.now()}`,
              conversation_id: convId,
              role: "assistant",
              content: acc,
              token_count: 0,
              model_id: selectedModel || null,
              created_at: new Date().toISOString(),
            },
          ]);
        } else {
          setMessages(fresh);
        }
      } else if (acc.trim()) {
        hasAssistantReply = true;
        setMessages((prev) => [
          ...prev,
          {
            id: `local-${Date.now()}`,
            conversation_id: convId,
            role: "assistant",
            content: acc,
            token_count: 0,
            model_id: selectedModel || null,
            created_at: new Date().toISOString(),
          },
        ]);
      }
      if (!ctrl.signal.aborted && !gotError && !acc.trim() && !hasAssistantReply) {
        setError(
          "Koneksi ke model upstream terputus atau timeout tanpa mengirim jawaban. Klik Coba lagi atau pilih model lain.",
        );
      }
      onActivity();
    }
  }

  function sendText(raw: string) {
    const text = raw.trim();
    if (!text || streaming) return;
    setInput("");
    setMessages((prev) => [
      ...prev,
      {
        id: `tmp-${Date.now()}`,
        conversation_id: convId,
        role: "user",
        content: text,
        token_count: 0,
        model_id: selectedModel || null,
        created_at: new Date().toISOString(),
      },
    ]);
    void runStream(`/conversations/${convId}/chat`, {
      content: text,
      model_id: selectedModel || undefined,
      effort,
      kb_collection_ids: selectedKb ? [selectedKb] : [],
      agent_mode: agentMode,
    });
  }

  function onSend(e: FormEvent) {
    e.preventDefault();
    sendText(input);
  }

  const isEmpty = messages.length === 0 && !streaming;
  const composerNode = (
    <ChatComposer
      convId={convId}
      csrf={csrf}
      input={input}
      onInputChange={setInput}
      onSubmit={onSend}
      onStop={() => abortRef.current?.abort()}
      streaming={streaming}
      models={models}
      selectedModel={selectedModel}
      onSelectModel={onSelectModel}
      effort={effort}
      onSelectEffort={onSelectEffort}
      agentMode={agentMode}
      onToggleAgentMode={() => setAgentMode((v) => !v)}
      kbCollections={kbCollections}
      selectedKb={selectedKb}
      onSelectKb={setSelectedKb}
      attachedFiles={attachedFiles}
      onFilesChanged={() => void loadFiles()}
      t={t}
    />
  );

  return (
    <div className="flex h-full flex-col">
      <header
        className="flex h-13 shrink-0 items-center justify-between gap-3 border-b px-4"
        style={{ borderColor: "var(--border)" }}
      >
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            onClick={onToggleSidebar}
            className="rounded-lg p-1.5 transition hover:bg-[var(--surface-muted)]"
            style={{ color: "var(--ink-muted)" }}
            aria-label="Toggle sidebar"
          >
            <IconSidebar className="h-4.5 w-4.5" />
          </button>
          <span className="truncate text-sm font-medium">{convTitle}</span>
        </div>
        {meta && (
          <div className="flex shrink-0 flex-wrap items-center gap-1.5 font-mono text-[11px]">
            {meta.routed_tier && (
              <span
                className="rounded-full border px-2 py-0.5 font-medium"
                style={{
                  background: "var(--accent-soft)",
                  borderColor: "var(--accent)",
                  color: "var(--accent)",
                }}
                title={meta.routed_reason || "Intelligent Model Router"}
              >
                Auto:{meta.routed_tier} → {meta.model_id}
              </span>
            )}
            {meta.fallback_from && (
              <span
                className="rounded-full border px-2 py-0.5"
                style={{
                  background: "var(--surface-muted)",
                  borderColor: "var(--border)",
                  color: "var(--ink-muted)",
                }}
                title={`Fallback otomatis dari ${meta.fallback_from}${meta.fallback_reason ? ` (${meta.fallback_reason})` : ""}`}
              >
                {meta.fallback_reason ? `Auto-pindah (${meta.fallback_reason})` : "Fallback"} → {meta.model_id}
              </span>
            )}
            {meta.cache_hit && (
              <span
                className="rounded-full border px-2 py-0.5 font-semibold"
                style={{
                  background: "var(--accent-soft)",
                  borderColor: "var(--accent)",
                  color: "var(--ok)",
                }}
              >
                Cache HIT ({meta.cache_layer || "exact"}) · 0 tok
              </span>
            )}
            {(meta.cached_tokens ?? 0) > 0 && (
              <span
                className="rounded-full border px-2 py-0.5"
                style={{
                  background: "var(--surface-muted)",
                  borderColor: "var(--border)",
                  color: "var(--ok)",
                }}
                title="Provider Prompt Cache hit"
              >
                KV-Cache {(meta.cached_tokens ?? 0).toLocaleString()} tok
              </span>
            )}
            {(meta.tokens_saved ?? 0) > 0 && (
              <span
                className="rounded-full border px-2 py-0.5"
                style={{
                  background: "var(--surface-muted)",
                  borderColor: "var(--border)",
                  color: "var(--ok)",
                }}
              >
                Hemat {(meta.tokens_saved ?? 0).toLocaleString()} tok
              </span>
            )}
            {(meta.cost_usd ?? 0) > 0 && (
              <span
                className="rounded-full px-2 py-0.5"
                style={{ background: "var(--surface-muted)", color: "var(--ink-muted)" }}
              >
                ${(meta.cost_usd ?? 0) < 0.01 ? (meta.cost_usd ?? 0).toFixed(4) : (meta.cost_usd ?? 0).toFixed(2)}
              </span>
            )}
            <span
              className="rounded-full px-2.5 py-0.5"
              style={{ background: "var(--surface-muted)", color: "var(--ink-muted)" }}
            >
              {meta.prompt_tokens} / {meta.budget_tokens} tok
            </span>
          </div>
        )}
      </header>

      {isEmpty ? (
        <div className="flex flex-1 flex-col items-center justify-center px-5 pb-14">
          <div className="w-full max-w-2xl space-y-6">
            <div className="space-y-2">
              <div className="flex items-center gap-2.5">
                <HarnessMark className="h-8 w-8" />
                <span
                  className="font-mono text-[11px] uppercase tracking-wider"
                  style={{ color: "var(--ink-muted)" }}
                >
                  Harness Workspace
                </span>
              </div>
              <h2 className="text-2xl font-semibold tracking-tight sm:text-3xl">
                {t.welcomeGreeting}
              </h2>
              <p className="max-w-lg text-sm leading-relaxed" style={{ color: "var(--ink-muted)" }}>
                {t.welcomeSub}
              </p>
            </div>
            {composerNode}
            <div className="grid gap-2 sm:grid-cols-3">
              {[t.starter1, t.starter2, t.starter3].map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  disabled={models.length === 0}
                  onClick={() => sendText(prompt)}
                  className="group flex flex-col justify-between gap-2 rounded-xl border p-3.5 text-left text-xs leading-relaxed transition hover:border-[var(--accent)] hover:bg-[var(--surface-muted)] disabled:opacity-45"
                  style={{
                    background: "var(--surface)",
                    borderColor: "var(--border)",
                    color: "var(--ink-muted)",
                  }}
                >
                  <span className="transition group-hover:text-[var(--ink)]">{prompt}</span>
                  <span
                    className="font-mono text-[10px] opacity-60 transition group-hover:opacity-100"
                    style={{ color: "var(--accent)" }}
                  >
                    →
                  </span>
                </button>
              ))}
            </div>
            <p
              className="text-center font-mono text-[11px]"
              style={{ color: "var(--ink-muted)" }}
            >
              Auto Router · 5-Layer Cache · AI Guard · Knowledge Base RAG · Ctrl+V Screenshot
            </p>
          </div>
        </div>
      ) : (
        <>
          <div className="flex-1 overflow-y-auto px-4 pb-8 pt-6">
            <div className="mx-auto max-w-3xl space-y-6">
              <ContextSeenCard records={seenFiles} t={t} />
              {agentSteps.length > 0 && (
                <div
                  className="space-y-1.5 rounded-xl border px-3.5 py-2.5 text-xs"
                  style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <p className="font-semibold" style={{ color: "var(--accent)" }}>
                    Agent Orchestration (Plan → Execute → Verify)
                  </p>
                  <ul className="space-y-1">
                    {agentSteps.map((st) => (
                      <li key={st.step} className="flex items-center justify-between gap-2">
                        <span className="flex items-center gap-2">
                          <span
                            className={`inline-block h-2 w-2 rounded-full ${st.status === "running" ? "animate-ping" : ""}`}
                            style={{
                              background:
                                st.status === "done"
                                  ? "var(--ok)"
                                  : st.status === "error"
                                    ? "var(--danger)"
                                    : "var(--accent)",
                            }}
                          />
                          <span>{st.title}</span>
                        </span>
                        {st.latency_ms !== undefined && (
                          <span className="font-mono text-[11px]" style={{ color: "var(--ink-muted)" }}>
                            {(st.latency_ms / 1000).toFixed(1)}s
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {ragSources.length > 0 && (
                <details
                  className="rounded-xl border px-3.5 py-2.5 text-xs"
                  style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <summary className="cursor-pointer font-medium" style={{ color: "var(--accent)" }}>
                    Sitasi Knowledge Base ({ragSources.length} sumber terverifikasi)
                  </summary>
                  <ul className="mt-2 space-y-1.5">
                    {ragSources.map((src) => (
                      <li
                        key={`${src.citation}:${src.document_id}:${src.chunk_index}`}
                        className="rounded-lg border px-2.5 py-1.5"
                        style={{ background: "var(--bg)", borderColor: "var(--border)" }}
                      >
                        <div className="flex items-center justify-between gap-2 font-mono text-[11px]">
                          <span style={{ color: "var(--accent)" }}>
                            [{src.citation}] {src.document_title} ({src.collection_name} #{src.chunk_index})
                          </span>
                          <span style={{ color: "var(--ok)" }}>{Math.round(src.score * 100)}%</span>
                        </div>
                        <p className="mt-0.5 line-clamp-2" style={{ color: "var(--ink-muted)" }}>
                          {src.preview}
                        </p>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              {usedTools.length > 0 && (
                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  {usedTools.map((ut) => (
                    <span
                      key={`${ut.server}:${ut.tool}`}
                      className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono"
                      style={{
                        background: "var(--surface-muted)",
                        borderColor: "var(--border)",
                        color: "var(--accent)",
                      }}
                    >
                      <span>{ut.server === "built-in" ? "Alat:" : `Sandbox (${ut.server}):`}</span>
                      <span>{ut.tool}</span>
                    </span>
                  ))}
                </div>
              )}
              {guardNotice && (
                <div
                  className="rounded-xl border px-3.5 py-2 text-xs"
                  style={{
                    background: "var(--accent-soft)",
                    borderColor: "var(--accent)",
                    color: "var(--ink)",
                  }}
                >
                  {guardNotice}
                </div>
              )}

              {messages.map((m, idx) => {
                const isLastAssistant = m.role === "assistant" && idx === messages.length - 1;
                if (m.role === "user") {
                  return (
                    <div key={m.id} className="group flex flex-col items-end">
                      {editingId === m.id ? (
                        <div
                          className="w-full max-w-xl space-y-2 rounded-2xl border p-3"
                          style={{ background: "var(--surface)", borderColor: "var(--border-strong)" }}
                        >
                          <textarea
                            rows={3}
                            value={editDraft}
                            onChange={(e) => setEditDraft(e.target.value)}
                            className="w-full resize-none bg-transparent text-sm outline-none"
                          />
                          <div className="flex justify-end gap-2 text-xs">
                            <button
                              type="button"
                              onClick={() => setEditingId(null)}
                              className="rounded-lg border px-3 py-1.5"
                              style={{ borderColor: "var(--border)" }}
                            >
                              {t.cancel}
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                const next = editDraft.trim();
                                setEditingId(null);
                                if (next) {
                                  void runStream(`/conversations/${convId}/messages/${m.id}/edit`, {
                                    content: next,
                                    model_id: selectedModel || undefined,
                                    effort,
                                    kb_collection_ids: selectedKb ? [selectedKb] : [],
                                    agent_mode: agentMode,
                                  });
                                }
                              }}
                              className="rounded-lg px-3 py-1.5 font-medium"
                              style={{ background: "var(--accent)", color: "var(--accent-ink)" }}
                            >
                              {t.save}
                            </button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <div
                            className="max-w-[85%] rounded-2xl border px-4 py-2.5 text-[15px] leading-7 whitespace-pre-wrap break-words"
                            style={{ background: "var(--user-bubble)", borderColor: "var(--border)" }}
                          >
                            {m.content}
                          </div>
                          {!streaming && !m.id.startsWith("tmp-") && (
                            <button
                              type="button"
                              onClick={() => {
                                setEditingId(m.id);
                                setEditDraft(m.content);
                              }}
                              className="mt-1 inline-flex items-center gap-1 px-1 text-[11px] opacity-0 transition group-hover:opacity-100"
                              style={{ color: "var(--ink-muted)" }}
                            >
                              <IconEdit className="h-3 w-3" /> {t.edit}
                            </button>
                          )}
                        </>
                      )}
                    </div>
                  );
                }

                return (
                  <div key={m.id} className="flex gap-3.5">
                    <HarnessMark className="mt-1 h-7 w-7 shrink-0" />
                    <div className="min-w-0 flex-1">
                      <MarkdownView content={m.content} copyLabel={t.copy} copiedLabel={t.copied} />
                      <div
                        className="mt-2.5 flex flex-wrap items-center gap-3 text-xs"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        <button
                          type="button"
                          onClick={async () => {
                            await navigator.clipboard.writeText(m.content);
                            setCopiedId(m.id);
                            setTimeout(() => setCopiedId(null), 1500);
                          }}
                          className="inline-flex items-center gap-1 transition hover:text-[var(--ink)]"
                        >
                          {copiedId === m.id ? (
                            <IconCheck className="h-3.5 w-3.5" />
                          ) : (
                            <IconCopy className="h-3.5 w-3.5" />
                          )}
                          {copiedId === m.id ? t.copied : t.copy}
                        </button>
                        {isLastAssistant && !streaming && (
                          <>
                            <button
                              type="button"
                              onClick={() =>
                                sendText("Lanjutkan persis dari bagian terakhir yang terpotong tanpa mengulang kode sebelumnya.")
                              }
                              className="inline-flex items-center gap-1 transition hover:text-[var(--ink)]"
                            >
                              Lanjutkan
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                void runStream(`/conversations/${convId}/regenerate`, {
                                  model_id: selectedModel || undefined,
                                  effort,
                                  kb_collection_ids: selectedKb ? [selectedKb] : [],
                                  agent_mode: agentMode,
                                })
                              }
                              className="inline-flex items-center gap-1 transition hover:text-[var(--ink)]"
                            >
                              <IconRefresh className="h-3.5 w-3.5" />
                              {t.regenerate}
                            </button>
                          </>
                        )}
                        {m.model_id && (
                          <span className="font-mono text-[11px] opacity-70">{m.model_id}</span>
                        )}
                        {m.token_count > 0 && (
                          <span className="font-mono text-[11px] opacity-60">
                            · {m.token_count} tok
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}

              {streaming && (
                <div className="flex gap-3.5">
                  <HarnessMark className="mt-1 h-7 w-7 shrink-0 animate-pulse" />
                  <div className="min-w-0 flex-1 space-y-2">
                    {reasoningText && (
                      <details
                        className="rounded-xl border px-3 py-2 text-xs"
                        style={{ background: "var(--surface-muted)", borderColor: "var(--border)" }}
                      >
                        <summary className="cursor-pointer font-medium" style={{ color: "var(--ink-muted)" }}>
                          {t.thinkingLabel}
                        </summary>
                        <p className="mt-2 whitespace-pre-wrap leading-relaxed" style={{ color: "var(--ink-muted)" }}>
                          {reasoningText}
                        </p>
                      </details>
                    )}
                    {activeTool && (
                      <div
                        className="inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs"
                        style={{
                          background: "var(--surface-muted)",
                          borderColor: "var(--border)",
                          color: "var(--accent)",
                        }}
                      >
                        <span className="h-2 w-2 animate-ping rounded-full" style={{ background: "var(--accent)" }} />
                        <span>Menjalankan alat: {activeTool}...</span>
                      </div>
                    )}
                    {streamingText ? (
                      <MarkdownView
                        content={streamingText}
                        copyLabel={t.copy}
                        copiedLabel={t.copied}
                      />
                    ) : (
                      <div
                        className="inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs"
                        style={{
                          background: "var(--surface-muted)",
                          borderColor: "var(--border)",
                          color: "var(--ink-muted)",
                        }}
                      >
                        <span
                          className="h-2 w-2 animate-pulse rounded-full"
                          style={{ background: "var(--accent)" }}
                        />
                        <span>
                          {queuePos > 0
                            ? `${t.queuePrefix}${queuePos} — ${t.streaming}`
                            : activeTool
                              ? `Menjalankan alat: ${activeTool}...`
                              : "Menunggu respons model..."}
                          {elapsedSec > 0 ? ` (${elapsedSec} dtk)` : ""}
                        </span>
                      </div>
                    )}
                  </div>
                </div>
              )}

              {error && (
                <div
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs sm:text-sm"
                  style={{
                    background: "var(--danger-soft)",
                    borderColor: "var(--danger)",
                    color: "var(--danger)",
                  }}
                >
                  <span className="flex-1">{error}</span>
                  {!streaming && messages.length > 0 && (
                    <button
                      type="button"
                      onClick={() =>
                        void runStream(`/conversations/${convId}/regenerate`, {
                          model_id: selectedModel || undefined,
                          effort,
                          kb_collection_ids: selectedKb ? [selectedKb] : [],
                          agent_mode: agentMode,
                        })
                      }
                      className="shrink-0 rounded-lg border px-3 py-1 text-xs font-medium transition hover:opacity-85"
                      style={{
                        borderColor: "var(--danger)",
                        background: "var(--surface)",
                        color: "var(--ink)",
                      }}
                    >
                      Coba lagi
                    </button>
                  )}
                </div>
              )}
              <div ref={endRef} />
            </div>
          </div>

          <div className="shrink-0 px-4 pb-4 pt-2">
            <div className="mx-auto max-w-3xl">{composerNode}</div>
          </div>
        </>
      )}
    </div>
  );
}
