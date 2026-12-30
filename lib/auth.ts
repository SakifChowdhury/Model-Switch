import crypto from "crypto";
import type { NextRequest } from "next/server";

export const SESSION_COOKIE_NAME = "ms_dash_session";
export const SESSION_MAX_AGE_SECONDS = 60 * 60 * 12;
export const MIN_HOSTED_PASSWORD_LENGTH = 16;

const ALLOWED_EXACT_PATHS = new Set([
  "api/v1/health",
  "api/v1/health/stats",
  "api/v1/models",
  "api/v1/providers",
  "api/v1/providers/sync",
  "api/v1/providers/adapter-types/available",
  "api/v1/requests",
  "api/v1/chat/completions",
  "v1/models",
  "v1/chat/completions",
]);

const ALLOWED_PREFIX_PATTERNS = [
  /^api\/v1\/models\/[a-zA-Z0-9_-]+(\/(enable|disable|reset-circuit))?$/,
  /^api\/v1\/providers\/[a-zA-Z0-9_-]+(\/sync)?$/,
  /^api\/v1\/requests\/[a-zA-Z0-9_-]+$/,
];

export function isHostedEnvironment(): boolean {
  return Boolean(process.env.VERCEL || process.env.DASHBOARD_HOSTED === "true");
}

export function getDashboardPassword(): string {
  return process.env.DASHBOARD_PASSWORD || "";
}

export function isAuthRequired(): boolean {
  return isHostedEnvironment() || getDashboardPassword().length > 0;
}

export function isAuthMisconfigured(): boolean {
  // The login endpoint has no lockout, so a hosted copy refuses short passwords.
  return isHostedEnvironment() && getDashboardPassword().length < MIN_HOSTED_PASSWORD_LENGTH;
}

function getSigningSecret(): string {
  return (
    process.env.DASHBOARD_SESSION_SECRET ||
    process.env.ADMIN_API_KEY ||
    process.env.ROUTER_API_KEY ||
    getDashboardPassword()
  );
}

export function createSessionToken(): string {
  const payload = `ms-session:${Date.now()}`;
  const sig = crypto
    .createHmac("sha256", getSigningSecret())
    .update(payload)
    .digest("hex");
  return `${payload}.${sig}`;
}

export function verifySessionToken(token: string | undefined): boolean {
  if (!token) return false;
  const dot = token.lastIndexOf(".");
  if (dot <= 0) return false;
  const payload = token.slice(0, dot);
  const sig = token.slice(dot + 1);
  if (!payload.startsWith("ms-session:")) return false;

  const issuedAt = Number(payload.slice("ms-session:".length));
  const ageMs = Date.now() - issuedAt;
  if (!Number.isFinite(ageMs) || ageMs < 0 || ageMs > SESSION_MAX_AGE_SECONDS * 1000) return false;

  const expected = crypto
    .createHmac("sha256", getSigningSecret())
    .update(payload)
    .digest("hex");

  const sigBuf = Buffer.from(sig, "utf8");
  const expBuf = Buffer.from(expected, "utf8");
  if (sigBuf.length !== expBuf.length) return false;
  return crypto.timingSafeEqual(sigBuf, expBuf);
}

export function verifyPassword(candidate: string): boolean {
  const expected = getDashboardPassword();
  if (!expected || !candidate) return false;
  const a = Buffer.from(candidate, "utf8");
  const b = Buffer.from(expected, "utf8");
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

export function hasValidSession(req: NextRequest): boolean {
  const cookie = req.cookies.get(SESSION_COOKIE_NAME)?.value;
  return verifySessionToken(cookie);
}

export function verifyCsrfOrigin(req: NextRequest): boolean {
  const method = req.method.toUpperCase();
  if (method === "GET" || method === "HEAD" || method === "OPTIONS") {
    return true;
  }
  const host = (req.headers.get("x-forwarded-host") || req.headers.get("host") || "").toLowerCase();
  if (!host) return false;

  const origin = req.headers.get("origin");
  if (origin) {
    try {
      return new URL(origin).host.toLowerCase() === host;
    } catch {
      return false;
    }
  }
  const referer = req.headers.get("referer");
  if (referer) {
    try {
      return new URL(referer).host.toLowerCase() === host;
    } catch {
      return false;
    }
  }
  return false;
}

export function isAllowedProxyPath(rawPath: string): boolean {
  const clean = rawPath.replace(/^\/+|\/+$/g, "");
  if (clean.includes("..")) return false;
  if (ALLOWED_EXACT_PATHS.has(clean)) return true;
  return ALLOWED_PREFIX_PATTERNS.some((re) => re.test(clean));
}
