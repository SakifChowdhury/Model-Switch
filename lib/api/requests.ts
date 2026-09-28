import { apiClient } from "./client";
import { RoutingRequestRead } from "@/types";

export async function getRecentRequests(
  limit: number = 50,
  offset: number = 0
): Promise<RoutingRequestRead[]> {
  return apiClient<RoutingRequestRead[]>(
    `/api/v1/requests?limit=${limit}&offset=${offset}`
  );
}

export async function getRequestDetail(
  requestId: string
): Promise<RoutingRequestRead> {
  return apiClient<RoutingRequestRead>(`/api/v1/requests/${requestId}`);
}
