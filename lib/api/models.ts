import { apiClient } from "./client";
import { Model } from "@/types";

export interface GetModelsFilter {
  provider_id?: string;
  capability?: string;
  enabled_only?: boolean;
}

export async function getModels(filters?: GetModelsFilter): Promise<Model[]> {
  const query = new URLSearchParams();
  if (filters?.provider_id) query.set("provider_id", filters.provider_id);
  if (filters?.capability) query.set("capability", filters.capability);
  if (filters?.enabled_only) query.set("enabled_only", "true");

  const qs = query.toString();
  return apiClient<Model[]>(`/api/v1/models${qs ? `?${qs}` : ""}`);
}

export async function getModel(modelDbId: string): Promise<Model> {
  return apiClient<Model>(`/api/v1/models/${modelDbId}`);
}

export async function enableModel(modelDbId: string): Promise<Model> {
  return apiClient<Model>(`/api/v1/models/${modelDbId}/enable`, {
    method: "POST",
  });
}

export async function disableModel(modelDbId: string): Promise<Model> {
  return apiClient<Model>(`/api/v1/models/${modelDbId}/disable`, {
    method: "POST",
  });
}

export async function resetModelCircuit(modelDbId: string): Promise<Model> {
  return apiClient<Model>(`/api/v1/models/${modelDbId}/reset-circuit`, {
    method: "POST",
  });
}
