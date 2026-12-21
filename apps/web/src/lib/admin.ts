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
  injection_mode: "off" | "warn" | "block";
  output_filter: boolean;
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
  cache_ttl_sec: number;
  stats: {
    entries: number;
    hits: number;
    misses: number;
    tokens_saved_cache: number;
    tokens_saved_compression: number;
  };
}

export function maskKeyPrefix(prefix: string): string {
  return `${prefix}••••••••`;
}
