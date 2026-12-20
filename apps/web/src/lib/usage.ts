export interface UsageLogItem {
  id: string;
  model_id: string;
  source: string;
  tokens_in: number;
  tokens_out: number;
  latency_ms: number;
  status: string;
  created_at: string;
}

export interface ModelUsageItem {
  model_id: string;
  requests: number;
  tokens_in: number;
  tokens_out: number;
  avg_latency_ms: number;
}

export interface UserUsageSummary {
  today_tokens_used: number;
  daily_token_quota: number;
  rate_limit_rpm: number;
  total_requests: number;
  total_tokens_in: number;
  total_tokens_out: number;
  by_model: ModelUsageItem[];
  recent: UsageLogItem[];
}

export function quotaPercent(used: number, quota: number): number {
  if (quota <= 0) return 100;
  return Math.min(100, Math.round((used / quota) * 100));
}

export function formatLatencyMs(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)} s`;
  return `${ms} ms`;
}
