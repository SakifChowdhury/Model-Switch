import { apiClient } from "./client";
import { Provider } from "@/types";

export async function getProviders(): Promise<Provider[]> {
  return apiClient<Provider[]>("/api/v1/providers");
}

export async function getProvider(providerId: string): Promise<Provider> {
  return apiClient<Provider>(`/api/v1/providers/${providerId}`);
}

export async function getAdapterTypes(): Promise<string[]> {
  return apiClient<string[]>("/api/v1/providers/adapter-types/available");
}
