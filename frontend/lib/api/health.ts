import { apiClient } from "./client";
import { HealthResponse, DashboardStats } from "@/types";

export async function getHealth(): Promise<HealthResponse> {
  return apiClient<HealthResponse>("/api/v1/health");
}

export async function getDashboardStats(): Promise<DashboardStats> {
  return apiClient<DashboardStats>("/api/v1/health/stats");
}

export async function getProviderHealthProbe(providerId: string): Promise<{
  provider: string;
  healthy: boolean;
  model_results: Array<{
    model_id: string;
    healthy: boolean;
    latency_ms?: number | null;
    error?: string | null;
  }>;
}> {
  return apiClient(`/api/v1/health/providers/${providerId}`);
}
