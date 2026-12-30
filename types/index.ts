export interface Provider {
  id: string;
  name: string;
  display_name: string;
  adapter_type: string;
  api_key_env_var: string;
  base_url?: string | null;
  status: "active" | "inactive" | "error";
  created_at: string;
  updated_at: string;
}

export interface Model {
  id: string;
  provider_id: string;
  model_id: string;
  display_name: string;
  capabilities: string[];
  context_window?: number | null;
  priority: number;
  is_enabled: boolean;
  health_status: "healthy" | "degraded" | "unhealthy";
  consecutive_failures?: number;
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  avg_latency_ms?: number | null;
  total_tokens_used: number;
  provider?: Provider;
  created_at: string;
  updated_at: string;
}

export interface HealthResponse {
  status: "healthy" | "degraded" | "unhealthy";
  database: string;
  models_healthy: number;
  models_degraded: number;
  models_unhealthy: number;
  models_disabled: number;
}

export interface ModelStatsSummary {
  model_id: string;
  provider_name: string;
  display_name: string;
  health_status: "healthy" | "degraded" | "unhealthy";
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  avg_latency_ms?: number | null;
  total_tokens_used: number;
}

export interface RecentFailure {
  routing_request_id: string;
  model_display_name: string;
  provider_name: string;
  error_code?: string | null;
  error_message?: string | null;
  occurred_at: string;
}

export interface DashboardStats {
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  fallback_rate: number;
  models: ModelStatsSummary[];
  recent_failures: RecentFailure[];
}

export interface TokenUsage {
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  total_tokens?: number | null;
}

export interface FallbackStep {
  attempt_number: number;
  provider: string;
  model_id: string;
  status: "success" | "failed" | "skipped";
  latency_ms?: number | null;
  error_code?: string | null;
  error_message?: string | null;
}

export interface ChatMessage {
  role: "system" | "user" | "assistant";
  content: string;
}

export interface RouterRequest {
  messages: ChatMessage[];
  model?: string;
  preferred_model_id?: string;
  preferred_provider?: string;
  capability?: string;
  requirements?: Record<string, boolean>;
  required_capabilities?: string[];
  temperature?: number;
  max_tokens?: number;
  metadata?: Record<string, unknown>;
}

export interface RouterResponse {
  request_id: string;
  provider: string;
  model_id: string;
  model?: string;
  content: string;
  generated_text?: string;
  finish_reason?: string | null;
  usage: TokenUsage;
  latency_ms: number;
  fallback_occurred: boolean;
  fallback_chain: FallbackStep[];
  success: boolean;
  status: string;
  error?: string | null;
  metadata?: Record<string, unknown>;
}

export interface RequestAttemptRead {
  id: string;
  attempt_number: number;
  model_id?: string | null;
  status: string;
  latency_ms?: number | null;
  error_code?: string | null;
  error_message?: string | null;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  total_tokens?: number | null;
  created_at: string;
}

export interface RoutingRequestRead {
  id: string;
  requested_capability?: string | null;
  status: string;
  winning_model_id?: string | null;
  total_latency_ms?: number | null;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  total_tokens?: number | null;
  created_at: string;
  attempts: RequestAttemptRead[];
}
