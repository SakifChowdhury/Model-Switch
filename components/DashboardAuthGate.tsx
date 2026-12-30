"use client";

import React, { useEffect, useState } from "react";
import { Lock } from "lucide-react";

interface AuthStatus {
  authRequired: boolean;
  authenticated: boolean;
  misconfigured: boolean;
}

export function DashboardAuthGate({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    fetch("/api/auth/login", { credentials: "same-origin" })
      .then((r) => r.json())
      .then((data: AuthStatus) => setStatus(data))
      .catch(() =>
        setStatus({ authRequired: true, authenticated: false, misconfigured: false })
      );
  }, []);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        setError(body?.error?.message || "Invalid password.");
        return;
      }
      // Reload so everything outside this gate, such as the sidebar, refetches too.
      window.location.reload();
    } catch {
      setError("Failed to contact authentication endpoint.");
    } finally {
      setSubmitting(false);
    }
  }

  if (status === null) {
    return (
      <div className="min-h-[60vh] flex items-center justify-center font-mono text-xs text-zinc-400">
        Checking session...
      </div>
    );
  }

  if (status.misconfigured) {
    return (
      <div className="min-h-[60vh] flex items-center justify-center p-6">
        <div className="max-w-md bg-rose-950/40 border border-rose-800 rounded-lg p-5 font-mono text-xs text-rose-200 space-y-2">
          <div className="font-bold text-rose-300">Dashboard Disabled (Password Not Set)</div>
          <p>
            Set <code>DASHBOARD_PASSWORD</code> to at least 16 characters on the server, then
            redeploy. All proxy requests are refused until then.
          </p>
        </div>
      </div>
    );
  }

  if (status.authRequired && !status.authenticated) {
    return (
      <div className="min-h-[60vh] flex items-center justify-center p-6">
        <form
          onSubmit={handleSubmit}
          className="w-full max-w-sm bg-zinc-900 border border-zinc-800 rounded-xl p-6 font-mono space-y-4"
        >
          <div className="flex items-center gap-2 text-zinc-100 font-semibold text-sm">
            <Lock className="w-4 h-4 text-emerald-400" />
            <span>Model Switcher Login</span>
          </div>
          <p className="text-xs text-zinc-400">
            Enter your server dashboard password to access router controls.
          </p>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Dashboard password"
            required
            className="w-full bg-zinc-950 border border-zinc-800 rounded px-3 py-2 text-xs text-zinc-100 focus:outline-none focus:border-zinc-600"
          />
          {error && <div className="text-xs text-rose-400">{error}</div>}
          <button
            type="submit"
            disabled={submitting}
            className="w-full py-2 rounded bg-emerald-600 hover:bg-emerald-500 text-zinc-950 font-bold text-xs transition-colors disabled:opacity-50"
          >
            {submitting ? "Signing in..." : "Sign In"}
          </button>
        </form>
      </div>
    );
  }

  return <>{children}</>;
}
