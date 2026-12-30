"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  LayoutDashboard,
  Terminal,
  Bot,
  Cpu,
  Server,
  Activity,
  GitFork,
  Radio,
} from "lucide-react";
import { getHealth } from "@/lib/api/health";
import { HealthResponse } from "@/types";

const NAV_ITEMS = [
  { label: "Dashboard", href: "/", icon: LayoutDashboard },
  { label: "Playground", href: "/playground", icon: Terminal },
  { label: "Harness", href: "/harness", icon: Bot },
  { label: "Models", href: "/models", icon: Cpu },
  { label: "Providers", href: "/providers", icon: Server },
  { label: "Requests", href: "/requests", icon: Activity },
];

export function Sidebar() {
  const pathname = usePathname();
  const [health, setHealth] = useState<HealthResponse | null>(null);

  useEffect(() => {
    let mounted = true;

    async function checkHealth() {
      try {
        const data = await getHealth();
        if (mounted) setHealth(data);
      } catch {
        if (mounted) {
          setHealth({
            status: "unhealthy",
            database: "disconnected",
            models_healthy: 0,
            models_degraded: 0,
            models_unhealthy: 0,
            models_disabled: 0,
          });
        }
      }
    }

    checkHealth();
    // Poll every 20 seconds
    const interval = setInterval(checkHealth, 20000);
    return () => {
      mounted = false;
      clearInterval(interval);
    };
  }, []);

  const isHealthy = health?.status === "healthy";
  const isDegraded = health?.status === "degraded";

  return (
    <aside className="w-64 border-r border-zinc-800 bg-zinc-950/80 backdrop-blur-md flex flex-col justify-between h-screen fixed top-0 left-0 z-30 select-none">
      {/* Top Branding */}
      <div>
        <div className="h-16 border-b border-zinc-800/80 flex items-center px-5 gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-zinc-900 border border-zinc-700/80 flex items-center justify-center text-zinc-100 shadow-inner">
            <GitFork className="w-4 h-4 text-emerald-400 rotate-90" />
          </div>
          <div>
            <div className="text-xs font-mono font-bold tracking-wider text-zinc-100 uppercase">
              Model Router
            </div>
            <div className="text-[10px] font-mono text-zinc-400">
              Inference & Failover
            </div>
          </div>
        </div>

        {/* Navigation links */}
        <nav className="p-3 space-y-1">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive =
              item.href === "/"
                ? pathname === "/"
                : pathname.startsWith(item.href);

            return (
              <Link
                key={item.href}
                href={item.href}
                className={`flex items-center gap-3 px-3 py-2 rounded-md text-xs font-medium transition-colors ${
                  isActive
                    ? "bg-zinc-800 text-zinc-100 shadow-sm border border-zinc-700/50"
                    : "text-zinc-400 hover:text-zinc-200 hover:bg-zinc-900/60"
                }`}
              >
                <Icon
                  className={`w-4 h-4 ${
                    isActive ? "text-emerald-400" : "text-zinc-500"
                  }`}
                />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>
      </div>

      {/* Bottom Status footer */}
      <div className="p-4 border-t border-zinc-800/80 bg-zinc-950">
        <div className="bg-zinc-900/60 border border-zinc-800 rounded-md p-3">
          <div className="flex items-center justify-between mb-1.5">
            <span className="text-[10px] font-mono text-zinc-400 uppercase tracking-wider">
              System Status
            </span>
            <Radio className="w-3 h-3 text-zinc-500 animate-pulse" />
          </div>
          <div className="flex items-center gap-2">
            <span
              className={`w-2 h-2 rounded-full ${
                isHealthy
                  ? "bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.6)]"
                  : isDegraded
                  ? "bg-amber-400"
                  : "bg-rose-400"
              }`}
            />
            <span className="text-xs font-medium text-zinc-200 capitalize font-mono">
              {health?.status || "Connecting..."}
            </span>
          </div>
          {health && (
            <div className="text-[10px] font-mono text-zinc-400 mt-2 flex justify-between">
              <span>{health.models_healthy} models active</span>
              <span>DB: {health.database}</span>
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
