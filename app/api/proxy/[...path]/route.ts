import { NextRequest, NextResponse } from "next/server";
import {
  hasValidSession,
  isAllowedProxyPath,
  isAuthMisconfigured,
  isAuthRequired,
  verifyCsrfOrigin,
} from "@/lib/auth";

/**
 * Server-side proxy for the Model Switcher backend.
 *
 * Keeps ROUTER_API_KEY and ADMIN_API_KEY strictly on the server (never exposed
 * in browser bundles or NEXT_PUBLIC_* variables), enforces dashboard login when
 * hosted or password-protected, enforces CSRF origin checks on mutations, and
 * restricts forwarding to the exact paths the dashboard needs.
 */
function getBackendUrl(req: NextRequest): string {
  const configured = process.env.BACKEND_API_URL || process.env.NEXT_PUBLIC_API_BASE_URL;
  if (configured) return configured.replace(/\/+$/, "");
  // On Vercel the Python router is deployed on this same domain.
  if (process.env.VERCEL) return `https://${req.headers.get("host")}`;
  return "http://127.0.0.1:8000";
}

// Agent steps can wait on several models in turn before the first token.
export const maxDuration = 60;

const FORWARDED_RESPONSE_HEADERS = [
  "content-type",
  "x-router-provider",
  "x-router-model",
  "x-router-fallback-occurred",
  "x-router-attempts",
];

async function proxyRequest(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
) {
  if (isAuthMisconfigured()) {
    return NextResponse.json(
      {
        error: {
          code: "dashboard_unconfigured",
          message: "Dashboard proxy disabled: DASHBOARD_PASSWORD must be configured when hosted.",
        },
      },
      { status: 503 }
    );
  }

  if (isAuthRequired() && !hasValidSession(req)) {
    return NextResponse.json(
      { error: { code: "unauthorized", message: "Dashboard login required." } },
      { status: 401 }
    );
  }

  if (!verifyCsrfOrigin(req)) {
    return NextResponse.json(
      { error: { code: "csrf_rejected", message: "Cross-site request rejected." } },
      { status: 403 }
    );
  }

  const { path } = await context.params;
  const targetPath = path.join("/");
  if (!isAllowedProxyPath(targetPath)) {
    return NextResponse.json(
      { error: { code: "forbidden_path", message: `Proxy path '${targetPath}' is not allowed.` } },
      { status: 403 }
    );
  }

  const search = req.nextUrl.search || "";
  const url = `${getBackendUrl(req)}/${targetPath}${search}`;

  const isMutation = !["GET", "HEAD", "OPTIONS"].includes(req.method.toUpperCase());
  const isChat = targetPath.endsWith("chat/completions") || targetPath.endsWith("router/chat");
  const token =
    isMutation && !isChat
      ? process.env.ADMIN_API_KEY || process.env.ROUTER_API_KEY
      : process.env.ROUTER_API_KEY || process.env.ADMIN_API_KEY;

  const headers = new Headers();
  const contentType = req.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  headers.set("accept", req.headers.get("accept") || "application/json");
  if (token) {
    headers.set("authorization", `Bearer ${token}`);
  }

  const init: RequestInit = {
    method: req.method,
    headers,
    signal: req.signal,
    redirect: "manual",
  };
  if (isMutation) {
    init.body = await req.arrayBuffer();
  }

  try {
    const upstream = await fetch(url, init);
    const respHeaders = new Headers({ "cache-control": "no-store" });
    for (const name of FORWARDED_RESPONSE_HEADERS) {
      const value = upstream.headers.get(name);
      if (value) respHeaders.set(name, value);
    }
    // Pass the body through unbuffered so streamed model output arrives live.
    return new NextResponse(upstream.body, {
      status: upstream.status,
      headers: respHeaders,
    });
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : "Backend unreachable";
    return NextResponse.json(
      { error: { code: "proxy_error", message } },
      { status: 502 }
    );
  }
}

export const GET = proxyRequest;
export const POST = proxyRequest;
export const PATCH = proxyRequest;
export const PUT = proxyRequest;
export const DELETE = proxyRequest;
