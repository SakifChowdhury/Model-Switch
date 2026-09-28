import { apiClient } from "./client";
import { RouterRequest, RouterResponse } from "@/types";

export async function sendChatCompletion(
  payload: RouterRequest
): Promise<RouterResponse> {
  return apiClient<RouterResponse>("/api/v1/chat/completions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
