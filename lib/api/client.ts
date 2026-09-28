/**
 * Centralized API client for communicating with the AI Model Router backend.
 */

export class ApiError extends Error {
  status: number;
  code?: string;
  details?: any;

  constructor(message: string, status: number, code?: string, details?: any) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function getBaseUrl(): string {
  // 1. Explicit env var (local or production deployed backend)
  if (process.env.NEXT_PUBLIC_API_BASE_URL) {
    return process.env.NEXT_PUBLIC_API_BASE_URL.replace(/\/+$/, "");
  }
  // 2. Browser window origin fallback
  if (typeof window !== "undefined") {
    return window.location.origin;
  }
  // 3. SSR fallback to local default backend
  return "http://localhost:8000";
}

export async function apiClient<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const baseUrl = getBaseUrl();
  const url = `${baseUrl}${endpoint.startsWith("/") ? "" : "/"}${endpoint}`;

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
    ...((options.headers as Record<string, string>) || {}),
  };

  try {
    const res = await fetch(url, {
      ...options,
      headers,
    });

    if (!res.ok) {
      let errorMessage = `HTTP error ${res.status}: ${res.statusText}`;
      let errorCode: string | undefined;
      let details: any;

      try {
        const errorJson = await res.json();
        if (errorJson.error) {
          errorMessage = errorJson.error.message || errorMessage;
          errorCode = errorJson.error.code;
          details = errorJson.error;
        } else if (errorJson.detail) {
          if (typeof errorJson.detail === "string") {
            errorMessage = errorJson.detail;
          } else if (typeof errorJson.detail === "object") {
            errorMessage = errorJson.detail.message || JSON.stringify(errorJson.detail);
            errorCode = errorJson.detail.code;
          }
        }
      } catch {
        // Response was not JSON
      }

      throw new ApiError(errorMessage, res.status, errorCode, details);
    }

    if (res.status === 204) {
      return null as T;
    }

    return await res.json();
  } catch (err: any) {
    if (err instanceof ApiError) {
      throw err;
    }
    // Network or abort errors
    throw new ApiError(
      err.message || "Failed to communicate with the Model Router server. Ensure backend is running.",
      0,
      "network_error"
    );
  }
}
