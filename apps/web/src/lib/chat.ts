import { ApiError, readCsrfCookie } from "@/lib/api";

export interface ModelPublic {
  id: string;
  display_name: string;
  provider_name?: string | null;
  context_limit: number;
  max_output: number;
  temperature?: number;
  supports_tools: boolean;
  concurrency_limit: number;
}

export interface MessageItem {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  token_count: number;
  model_id: string | null;
  created_at: string;
}

export interface ChatMeta {
  model_id: string;
  prompt_tokens: number;
  budget_tokens: number;
  dropped_turns: number;
  summarized: boolean;
  cache_hit?: boolean;
  cache_layer?: string;
  tokens_saved?: number;
  routed_tier?: string | null;
  routed_reason?: string | null;
  fallback_from?: string | null;
  fallback_reason?: string | null;
  cached_tokens?: number;
  cost_usd?: number;
}

export interface SseEvent {
  event: string;
  data: Record<string, unknown>;
}

export function parseSseBlocks(buffer: string): { events: SseEvent[]; rest: string } {
  const normalized = buffer.replace(/\r\n/g, "\n");
  const parts = normalized.split("\n\n");
  const rest = parts.pop() ?? "";
  const events: SseEvent[] = [];
  for (const rawBlock of parts) {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of rawBlock.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    }
    if (dataLines.length === 0) continue;
    try {
      const parsed = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
      events.push({ event: eventName, data: parsed });
    } catch {
      // Ignore malformed SSE payload
    }
  }
  return { events, rest };
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export async function streamSsePost(
  path: string,
  body: Record<string, unknown>,
  opts: { csrfToken?: string; signal: AbortSignal; onEvent: (ev: SseEvent) => void },
): Promise<void> {
  const csrf = opts.csrfToken || readCsrfCookie();
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    credentials: "include",
    signal: opts.signal,
    headers: {
      "Content-Type": "application/json",
      ...(csrf ? { "X-CSRF-Token": csrf } : {}),
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const err = (await res.json().catch(() => null)) as { detail?: string } | null;
    throw new ApiError(res.status, err?.detail ?? `Stream error (${res.status})`);
  }
  if (!res.body) return;
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      if (buffer.trim()) {
        const { events } = parseSseBlocks(`${buffer}\n\n`);
        for (const ev of events) opts.onEvent(ev);
      }
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const { events, rest } = parseSseBlocks(buffer);
    buffer = rest;
    for (const ev of events) opts.onEvent(ev);
  }
}
