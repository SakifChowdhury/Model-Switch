/**
 * Centralized API client for communicating with the AI Model Router backend.
 *
 * Browser calls always go through the Next.js server-side proxy (`/api/proxy/*`)
 * so ROUTER_API_KEY and ADMIN_API_KEY never enter the browser bundle.
 */

export class ApiError extends Error {
  status: number;
  code?: string;
  details?: unknown;

  constructor(message: string, status: number, code?: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function getBaseUrl(): string {
  // Browser calls always route through the same-origin Next.js server proxy.
  if (typeof window !== "undefined") {
    return "/api/proxy";
  }
  // SSR fallback directly to backend URL
  return (
    process.env.BACKEND_API_URL ||
    process.env.NEXT_PUBLIC_API_BASE_URL ||
    "http://127.0.0.1:8000"
  ).replace(/\/+$/, "");
}

export async function apiClient<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const baseUrl = getBaseUrl();
  const normalizedEndpoint = endpoint.startsWith("/") ? endpoint : `/${endpoint}`;
  const url = `${baseUrl}${normalizedEndpoint}`;

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
    ...((options.headers as Record<string, string>) || {}),
  };

  try {
    const res = await fetch(url, {
      ...options,
      credentials: "same-origin",
      headers,
    });

    if (!res.ok) {
      let errorMessage = `HTTP error ${res.status}: ${res.statusText}`;
      let errorCode: string | undefined;
      let details: unknown;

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
  } catch (err: unknown) {
    if (err instanceof ApiError) {
      throw err;
    }
    const msg =
      err instanceof Error
        ? err.message
        : "Failed to communicate with the Model Router server. Ensure backend is running.";
    throw new ApiError(msg, 0, "network_error");
  }
}
