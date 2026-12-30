import { apiClient } from "./client";
import { Model } from "@/types";

export interface GetModelsFilter {
  provider_id?: string;
  capability?: string;
  enabled_only?: boolean;
}

interface RawModelResponse extends Partial<Model> {
  stats?: {
    total_requests?: number;
    successful_requests?: number;
    failed_requests?: number;
    avg_latency_ms?: number | null;
    total_tokens_used?: number;
    consecutive_failures?: number;
    health_status?: "healthy" | "degraded" | "unhealthy";
    circuit_open_until?: string | null;
  };
}

function normalizeModel(raw: RawModelResponse): Model {
  const s = raw.stats;
  return {
    id: raw.id || "",
    provider_id: raw.provider_id || "",
    model_id: raw.model_id || "",
    display_name: raw.display_name || raw.model_id || "",
    capabilities: raw.capabilities || [],
    context_window: raw.context_window ?? null,
    priority: raw.priority ?? 10,
    is_enabled: raw.is_enabled ?? true,
    health_status: s?.health_status ?? raw.health_status ?? "healthy",
    consecutive_failures: s?.consecutive_failures ?? raw.consecutive_failures ?? 0,
    total_requests: s?.total_requests ?? raw.total_requests ?? 0,
    successful_requests: s?.successful_requests ?? raw.successful_requests ?? 0,
    failed_requests: s?.failed_requests ?? raw.failed_requests ?? 0,
    avg_latency_ms: s?.avg_latency_ms ?? raw.avg_latency_ms ?? null,
    total_tokens_used: s?.total_tokens_used ?? raw.total_tokens_used ?? 0,
    provider: raw.provider,
    created_at: raw.created_at || "",
    updated_at: raw.updated_at || "",
  };
}

export async function getModels(filters?: GetModelsFilter): Promise<Model[]> {
  const query = new URLSearchParams();
  if (filters?.provider_id) query.set("provider_id", filters.provider_id);
  if (filters?.capability) query.set("capability", filters.capability);
  if (filters?.enabled_only) query.set("enabled_only", "true");

  const qs = query.toString();
  const data = await apiClient<RawModelResponse[]>(`/api/v1/models${qs ? `?${qs}` : ""}`);
  return data.map(normalizeModel);
}

export async function getModel(modelDbId: string): Promise<Model> {
  const data = await apiClient<RawModelResponse>(`/api/v1/models/${modelDbId}`);
  return normalizeModel(data);
}

export async function enableModel(modelDbId: string): Promise<Model> {
  const data = await apiClient<RawModelResponse>(`/api/v1/models/${modelDbId}/enable`, {
    method: "POST",
  });
  return normalizeModel(data);
}

export async function disableModel(modelDbId: string): Promise<Model> {
  const data = await apiClient<RawModelResponse>(`/api/v1/models/${modelDbId}/disable`, {
    method: "POST",
  });
  return normalizeModel(data);
}

export async function resetModelCircuit(modelDbId: string): Promise<Model> {
  const data = await apiClient<RawModelResponse>(`/api/v1/models/${modelDbId}/reset-circuit`, {
    method: "POST",
  });
  return normalizeModel(data);
}
