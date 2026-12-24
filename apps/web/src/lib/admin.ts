import { ModelUsageItem, UsageLogItem } from "@/lib/usage";

export interface ApiKeyItem {
  id: string;
  name: string;
  key_prefix: string;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

export interface ApiKeyCreated extends ApiKeyItem {
  raw_key: string;
}

export interface AdminUser {
  id: string;
  email: string;
  display_name: string;
  role: string;
  is_active: boolean;
  daily_token_quota: number;
  daily_cost_limit_usd?: number;
  rate_limit_rpm: number;
  today_tokens_used: number;
  created_at: string;
}

export interface AdminModel {
  id: string;
  display_name: string;
  provider_name?: string | null;
  base_url: string;
  has_api_key: boolean;
  context_limit: number;
  max_output: number;
  temperature?: number;
  supports_tools: boolean;
  concurrency_limit: number;
  price_input_per_1m?: number;
  price_cached_per_1m?: number;
  price_output_per_1m?: number;
  enabled: boolean;
}

export interface AdminProvider {
  id: string;
  name: string;
  kind: "auto" | "ollama" | "openai";
  base_url: string;
  has_api_key: boolean;
  default_concurrency: number;
  auto_sync: boolean;
  enabled: boolean;
  model_count: number;
  last_synced_at: string | null;
  last_error: string | null;
}

export interface ProviderSyncResult {
  provider: AdminProvider;
  synced: number;
  added: number;
  updated: number;
  disabled: number;
  error: string | null;
}

export interface AdminUsage {
  total_users: number;
  active_users: number;
  total_requests: number;
  total_tokens_in: number;
  total_tokens_out: number;
  total_cached_tokens?: number;
  total_tokens_saved?: number;
  total_cost_usd?: number;
  by_model: ModelUsageItem[];
  recent: UsageLogItem[];
}

export interface AdminToolFlags {
  calculator: boolean;
  web_fetch: boolean;
  web_search: boolean;
}

export interface AdminGuardSettings {
  redact_secrets: boolean;
  redact_pii_id: boolean;
  injection_mode: "off" | "warn" | "block";
  output_filter: boolean;
  custom_blocklist: string;
  cooldown_threshold: number;
  cooldown_sec: number;
}

export interface GuardIncidentItem {
  id: string;
  user_id: string | null;
  source: string;
  direction: string;
  action: string;
  categories: string;
  rules: string;
  severity: string;
  created_at: string;
}

export interface GuardIncidentSummary {
  total: number;
  blocked: number;
  redacted: number;
  warned: number;
  recent: GuardIncidentItem[];
}

export interface AdminMcpServer {
  id: string;
  name: string;
  base_url: string;
  has_api_key: boolean;
  enabled: boolean;
  allow_all_users: boolean;
  allowed_tools: string;
  tool_count: number;
  tool_names: string[];
  last_synced_at: string | null;
  last_error: string | null;
}

export interface AdminOptimizerSettings {
  compress_context: boolean;
  response_cache: boolean;
  semantic_cache: boolean;
  tool_cache: boolean;
  cache_ttl_sec: number;
  stats: {
    entries: number;
    hits: number;
    misses: number;
    tokens_saved_cache: number;
    tokens_saved_compression: number;
    provider_cached_tokens?: number;
    semantic_hits?: number;
    semantic_entries?: number;
    tool_cache_hits?: number;
    tool_cache_entries?: number;
  };
}

export interface ModelHealthItem {
  model_id: string;
  status: "healthy" | "degraded";
  cooldown_remaining_sec: number;
  successes: number;
  failures: number;
  avg_latency_ms: number;
  last_error: string;
}

export interface AdminRouterSettings {
  fast_model: string;
  code_model: string;
  reasoning_model: string;
  vision_model: string;
  fallback_models: string[];
  auto_fallback?: boolean;
  queue_spillover?: boolean;
  health?: ModelHealthItem[];
}

export interface EvalCaseItem {
  id: string;
  prompt: string;
  expected_keywords: string[];
  forbidden_keywords: string[];
  max_tokens: number;
}

export interface EvalSuiteItem {
  id: string;
  name: string;
  description: string;
  cases: EvalCaseItem[];
  created_at: string;
}

export interface EvalModelSummary {
  model_id: string;
  cases: number;
  avg_score: number;
  pass_rate: number;
  avg_latency_ms: number;
  total_tokens: number;
  total_cost_usd: number;
}

export interface EvalCaseResult {
  case_id: string;
  model_id: string;
  score: number;
  passed: boolean;
  error: string | null;
  latency_ms: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  guard_clean: boolean;
  matched_keywords: string[];
  missed_keywords: string[];
  forbidden_hits: string[];
  preview: string;
}

export interface EvalRunItem {
  id: string;
  suite_id: string;
  suite_name: string;
  model_ids: string[];
  status: string;
  summary: EvalModelSummary[];
  results: EvalCaseResult[];
  created_at: string;
}

export function maskKeyPrefix(prefix: string): string {
  return `${prefix}••••••••`;
}
