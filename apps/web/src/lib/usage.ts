export interface UsageLogItem {
  id: string;
  model_id: string;
  source: string;
  tokens_in: number;
  tokens_out: number;
  cached_tokens?: number;
  tokens_saved?: number;
  usage_kind?: string | null;
  estimated_system_tokens?: number | null;
  estimated_history_tokens?: number | null;
  estimated_tool_tokens?: number | null;
  api_profile?: string | null;
  context_saved_estimate?: number | null;
  error_code?: string | null;
  upstream_status?: number | null;
  request_id?: string | null;
  cost_usd?: number;
  cache_layer?: string;
  latency_ms: number;
  status: string;
  created_at: string;
}

export interface ModelUsageItem {
  model_id: string;
  requests: number;
  tokens_in: number;
  tokens_out: number;
  cached_tokens?: number;
  tokens_saved?: number;
  cost_usd?: number;
  avg_latency_ms: number;
}

export interface ProfileUsageItem {
  profile: string;
  requests: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  cached_tokens: number;
  cache_hit_saved_estimate: number;
  context_saved_estimate: number;
  context_other_estimate: number;
  outcomes: Record<string, { requests: number; tokens: number }>;
  usage_kind_tokens: Record<string, number>;
}

export interface GatewayDiagnosticItem {
  kind: "local_rejection" | "accounting_uncertain";
  request_id: string;
  code: string;
  route: string;
  http_status: number | null;
  tokens_in: number;
  tokens_out: number;
  cached_tokens: number;
  usage_kind: string;
  created_at: string;
}

export interface UserUsageSummary {
  today_tokens_used: number;
  daily_token_quota: number;
  today_cost_usd?: number;
  daily_cost_limit_usd?: number;
  rate_limit_rpm: number;
  total_requests: number;
  total_tokens_in: number;
  total_tokens_out: number;
  total_cached_tokens?: number;
  total_tokens_saved?: number;
  total_cost_usd?: number;
  total_zero_cost_tokens?: number;
  today_zero_cost_tokens?: number;
  by_model: ModelUsageItem[];
  recent: UsageLogItem[];
  gateway_diagnostics?: GatewayDiagnosticItem[];
  today_by_model?: ModelUsageItem[];
  today_by_profile?: ProfileUsageItem[];
  quota_window_start?: string;
  quota_window_end?: string;
  as_of?: string;
  today_usage_kind_tokens?: Record<string, number>;
  today_by_source?: Array<{
    source: string;
    requests: number;
    tokens_in: number;
    tokens_out: number;
    cached_tokens: number;
  }>;
}

export function quotaPercent(used: number, quota: number): number {
  if (quota <= 0) return 100;
  return Math.min(100, Math.round((used / quota) * 100));
}

export function formatLatencyMs(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)} s`;
  return `${ms} ms`;
}

export function formatUsd(amount?: number): string {
  const val = amount ?? 0;
  if (val <= 0) return "$0.00";
  if (val < 0.0001) return "<$0.0001";
  if (val < 0.01) return `$${val.toFixed(4)}`;
  return `$${val.toFixed(2)}`;
}

// Legacy SQLite rows are serialized without an offset; their stored time is UTC.
export function formatUtcTimestamp(value: string | undefined, locale: "id" | "en"): string {
  if (!value) return "—";
  const normalized = /(?:Z|[+-]\d{2}:\d{2})$/i.test(value) ? value : value + "Z";
  const date = new Date(normalized);
  if (!Number.isFinite(date.valueOf())) return "—";
  return new Intl.DateTimeFormat(locale === "id" ? "id-ID" : "en-GB", {
    timeZone: "UTC", year: "numeric", month: "short", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
  }).format(date) + " UTC";
}
