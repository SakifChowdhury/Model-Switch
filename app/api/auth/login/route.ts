import { NextRequest, NextResponse } from "next/server";
import {
  SESSION_COOKIE_NAME,
  SESSION_MAX_AGE_SECONDS,
  createSessionToken,
  hasValidSession,
  isAuthMisconfigured,
  isAuthRequired,
  verifyCsrfOrigin,
  verifyPassword,
} from "@/lib/auth";

export async function GET(req: NextRequest) {
  const authRequired = isAuthRequired();
  const misconfigured = isAuthMisconfigured();
  const authenticated = !authRequired || hasValidSession(req);
  return NextResponse.json({ authRequired, authenticated, misconfigured });
}

export async function POST(req: NextRequest) {
  if (isAuthMisconfigured()) {
    return NextResponse.json(
      { error: { code: "dashboard_unconfigured", message: "DASHBOARD_PASSWORD must be set to at least 16 characters on this hosted instance." } },
      { status: 503 }
    );
  }
  if (!verifyCsrfOrigin(req)) {
    return NextResponse.json(
      { error: { code: "csrf_rejected", message: "Cross-site login request rejected." } },
      { status: 403 }
    );
  }

  let password = "";
  try {
    const body = (await req.json()) as { password?: string };
    password = String(body.password || "");
  } catch {
    return NextResponse.json(
      { error: { code: "bad_request", message: "Invalid JSON payload." } },
      { status: 400 }
    );
  }

  if (!verifyPassword(password)) {
    return NextResponse.json(
      { error: { code: "invalid_credentials", message: "Invalid dashboard password." } },
      { status: 401 }
    );
  }

  const res = NextResponse.json({ authenticated: true });
  res.cookies.set(SESSION_COOKIE_NAME, createSessionToken(), {
    httpOnly: true,
    sameSite: "strict",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: SESSION_MAX_AGE_SECONDS,
  });
  return res;
}

export async function DELETE(req: NextRequest) {
  if (!verifyCsrfOrigin(req)) {
    return NextResponse.json(
      { error: { code: "csrf_rejected", message: "Cross-site logout request rejected." } },
      { status: 403 }
    );
  }
  const res = NextResponse.json({ authenticated: false });
  res.cookies.set(SESSION_COOKIE_NAME, "", {
    httpOnly: true,
    sameSite: "strict",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: 0,
  });
  return res;
}
