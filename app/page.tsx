"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  Server,
  Cpu,
  Activity,
  CheckCircle2,
  RefreshCw,
  ArrowRight,
  TrendingUp,
  Clock,
  Layers,
  ShieldCheck,
} from "lucide-react";
import { getHealth, getDashboardStats } from "@/lib/api/health";
import { getModels } from "@/lib/api/models";
import { getProviders } from "@/lib/api/providers";
import { getRecentRequests } from "@/lib/api/requests";
import {
  HealthResponse,
  DashboardStats,
  Model,
  Provider,
  RoutingRequestRead,
} from "@/types";
import { StatCard } from "@/components/StatCard";
import { StatusBadge } from "@/components/StatusBadge";
import { ModelTable } from "@/components/ModelTable";
import { LoadingSkeleton } from "@/components/LoadingSkeleton";
import { ErrorState } from "@/components/ErrorState";
import { EmptyState } from "@/components/EmptyState";
import { RequestDetailModal } from "@/components/RequestDetailModal";

export default function DashboardPage() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [models, setModels] = useState<Model[]>([]);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [recentRequests, setRecentRequests] = useState<RoutingRequestRead[]>([]);

  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedRequest, setSelectedRequest] = useState<RoutingRequestRead | null>(null);

  async function loadDashboardData() {
    try {
      setError(null);
      const [healthData, statsData, modelsData, providersData, requestsData] =
        await Promise.all([
          getHealth().catch(() => null),
          getDashboardStats().catch(() => null),
          getModels().catch(() => []),
          getProviders().catch(() => []),
          getRecentRequests(10).catch(() => []),
        ]);

      setHealth(healthData);
      setStats(statsData);
      setModels(modelsData);
      setProviders(providersData);
      setRecentRequests(requestsData);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load dashboard data");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }

  useEffect(() => {
    const t = setTimeout(() => {
      void loadDashboardData();
    }, 0);
    const interval = setInterval(() => {
      void loadDashboardData();
    }, 25000);
    return () => {
      clearTimeout(t);
      clearInterval(interval);
    };
  }, []);

  function handleManualRefresh() {
    setRefreshing(true);
    loadDashboardData();
  }

  // Calculate aggregates
  const totalRequests = stats?.total_requests || 0;
  const successfulRequests = stats?.successful_requests || 0;
  const failedRequests = stats?.failed_requests || 0;
  const successRate =
    totalRequests > 0
      ? `${((successfulRequests / totalRequests) * 100).toFixed(1)}%`
      : "N/A";
  const enabledModels = models.filter((m) => m.is_enabled);

  // Compute average latency across models with latency data
  const modelsWithLatency = models.filter((m) => m.avg_latency_ms != null && m.avg_latency_ms > 0);
  const avgLatency =
    modelsWithLatency.length > 0
      ? `${(
          modelsWithLatency.reduce((acc, m) => acc + (m.avg_latency_ms || 0), 0) /
          modelsWithLatency.length
        ).toFixed(0)} ms`
      : "N/A";

  const fallbackCount =
    stats && stats.fallback_rate > 0
      ? Math.round(stats.fallback_rate * totalRequests)
      : 0;

  return (
    <div className="space-y-8">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-zinc-800 pb-5">
        <div>
          <div className="flex items-center gap-3 mb-1">
            <h1 className="text-xl font-mono font-bold tracking-tight text-zinc-100">
              MODEL ROUTER
            </h1>
            <StatusBadge
              status={health ? health.status : loading ? "inactive" : "error"}
              size="sm"
            />
          </div>
          <p className="text-xs font-mono text-zinc-400">
            AI inference routing, capability matching & automated multi-provider failover
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            onClick={handleManualRefresh}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-zinc-300 transition-colors disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>
          <Link
            href="/playground"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-mono rounded bg-emerald-600 hover:bg-emerald-500 text-zinc-950 font-semibold transition-colors"
          >
            <span>Playground</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </Link>
        </div>
      </div>

      {error && <ErrorState message={error} onRetry={loadDashboardData} />}

      {/* A. System Overview Quick Cards */}
      <section className="space-y-3">
        <h2 className="text-xs font-mono font-bold uppercase tracking-wider text-zinc-400">
          System Overview
        </h2>
        {loading ? (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <LoadingSkeleton className="h-24" rows={4} />
          </div>
        ) : (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <StatCard
              label="Providers"
              value={providers.length}
              subValue={`${providers.filter((p) => p.status === "active").length} active`}
              icon={<Server className="w-4 h-4" />}
            />
            <StatCard
              label="Enabled Models"
              value={enabledModels.length}
              subValue={`${models.length} total registered`}
              icon={<Cpu className="w-4 h-4" />}
            />
            <StatCard
              label="Total Requests"
              value={totalRequests}
              subValue={`${successfulRequests} success / ${failedRequests} fail`}
              icon={<Activity className="w-4 h-4" />}
            />
            <StatCard
              label="Success Rate"
              value={successRate}
              subValue={avgLatency !== "N/A" ? `Avg ${avgLatency}` : "Zero errors"}
              indicator={totalRequests > 0 && failedRequests > 0 ? "warning" : "success"}
              icon={<TrendingUp className="w-4 h-4" />}
            />
          </div>
        )}

        {/* Secondary metric row */}
        {!loading && (
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs font-mono bg-zinc-900/30 border border-zinc-800 rounded-lg p-3 text-zinc-400">
            <div>
              <span className="text-zinc-400">Avg Latency:</span>{" "}
              <span className="text-zinc-200 font-semibold">{avgLatency}</span>
            </div>
            <div>
              <span className="text-zinc-400">Fallback Count:</span>{" "}
              <span className="text-zinc-200 font-semibold">{fallbackCount}</span>
            </div>
            <div>
              <span className="text-zinc-400">Fallback Rate:</span>{" "}
              <span className="text-zinc-200 font-semibold">
                {stats?.fallback_rate != null
                  ? `${(stats.fallback_rate * 100).toFixed(1)}%`
                  : "0.0%"}
              </span>
            </div>
            <div>
              <span className="text-zinc-400">Database:</span>{" "}
              <span
                className={`font-semibold uppercase ${
                  health?.database === "connected" ? "text-emerald-400" : "text-rose-400"
                }`}
              >
                {health?.database || "Unavailable"}
              </span>
            </div>
          </div>
        )}
      </section>

      {/* B. Provider Status */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-mono font-bold uppercase tracking-wider text-zinc-400">
            Provider Status
          </h2>
          <Link
            href="/providers"
            className="text-xs font-mono text-zinc-400 hover:text-zinc-200 flex items-center gap-1"
          >
            <span>Manage Providers</span>
            <ArrowRight className="w-3 h-3" />
          </Link>
        </div>

        {loading ? (
          <LoadingSkeleton className="h-32" />
        ) : providers.length === 0 ? (
          <EmptyState
            title="No providers registered"
            description="No AI providers are registered in the router database."
          />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {providers.map((provider) => {
              const providerModels = models.filter((m) => m.provider_id === provider.id);
              const providerReqs = providerModels.reduce((acc, m) => acc + (m.total_requests || 0), 0);
              const providerSuccess = providerModels.reduce((acc, m) => acc + (m.successful_requests || 0), 0);
              const providerRate = providerReqs > 0 ? `${((providerSuccess / providerReqs) * 100).toFixed(1)}%` : "N/A";

              return (
                <div
                  key={provider.id}
                  className="bg-zinc-900/50 border border-zinc-800 rounded-lg p-4 font-mono space-y-3"
                >
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="font-bold text-sm text-zinc-100 capitalize">
                        {provider.display_name}
                      </div>
                      <div className="text-[11px] text-zinc-400">
                        adapter: {provider.adapter_type}
                      </div>
                    </div>
                    <StatusBadge status={provider.status} size="sm" />
                  </div>

                  <div className="grid grid-cols-2 gap-2 text-xs pt-2 border-t border-zinc-800/80">
                    <div>
                      <div className="text-[10px] text-zinc-400">Models</div>
                      <div className="text-zinc-200 font-semibold">{providerModels.length} active</div>
                    </div>
                    <div>
                      <div className="text-[10px] text-zinc-400">Requests</div>
                      <div className="text-zinc-200 font-semibold">{providerReqs}</div>
                    </div>
                    <div>
                      <div className="text-[10px] text-zinc-400">Success Rate</div>
                      <div className="text-zinc-200 font-semibold">{providerRate}</div>
                    </div>
                    <div>
                      <div className="text-[10px] text-zinc-400">Env Key</div>
                      <div className="text-zinc-300 text-[11px] truncate">
                        {provider.api_key_env_var}
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* C. Model Registry */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-mono font-bold uppercase tracking-wider text-zinc-400">
            Model Registry ({models.length})
          </h2>
          <Link
            href="/models"
            className="text-xs font-mono text-zinc-400 hover:text-zinc-200 flex items-center gap-1"
          >
            <span>View All Models</span>
            <ArrowRight className="w-3 h-3" />
          </Link>
        </div>

        {loading ? (
          <LoadingSkeleton className="h-48" />
        ) : models.length === 0 ? (
          <EmptyState
            title="No models registered"
            description="Models will be loaded from the router database once registered."
          />
        ) : (
          <ModelTable
            models={models}
            compact
            onModelUpdated={(updated) => {
              setModels((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));
            }}
          />
        )}
      </section>

      {/* D. Recent Activity */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-mono font-bold uppercase tracking-wider text-zinc-400">
            Recent Routing Activity
          </h2>
          <Link
            href="/requests"
            className="text-xs font-mono text-zinc-400 hover:text-zinc-200 flex items-center gap-1"
          >
            <span>All Requests</span>
            <ArrowRight className="w-3 h-3" />
          </Link>
        </div>

        {loading ? (
          <LoadingSkeleton className="h-32" />
        ) : recentRequests.length === 0 ? (
          <EmptyState
            title="No recent routing activity"
            description="Requests sent through /api/v1/chat/completions or the Playground will appear here in real-time."
            action={
              <Link
                href="/playground"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-zinc-800 hover:bg-zinc-700 text-xs font-mono text-zinc-200 transition-colors"
              >
                Send Test Request
              </Link>
            }
          />
        ) : (
          <div className="border border-zinc-800 rounded-lg overflow-hidden bg-zinc-900/40">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs font-mono">
                <thead className="bg-zinc-900/80 border-b border-zinc-800 text-zinc-400 uppercase text-[11px] tracking-wider">
                  <tr>
                    <th className="py-2.5 px-4">Timestamp</th>
                    <th className="py-2.5 px-4">Request ID</th>
                    <th className="py-2.5 px-4">Capability</th>
                    <th className="py-2.5 px-4">Status</th>
                    <th className="py-2.5 px-4">Latency</th>
                    <th className="py-2.5 px-4">Fallback</th>
                    <th className="py-2.5 px-4 text-right">Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-800/60">
                  {recentRequests.map((req) => {
                    const isFallback =
                      req.status === "fallback" || (req.attempts && req.attempts.length > 1);

                    return (
                      <tr
                        key={req.id}
                        className="hover:bg-zinc-800/30 transition-colors cursor-pointer"
                        onClick={() => setSelectedRequest(req)}
                      >
                        <td className="py-3 px-4 text-zinc-400 text-[11px]">
                          {new Date(req.created_at).toLocaleTimeString()}
                        </td>
                        <td className="py-3 px-4 text-zinc-300 font-semibold truncate max-w-[120px]">
                          {req.id.slice(0, 8)}...
                        </td>
                        <td className="py-3 px-4 text-zinc-300 capitalize">
                          {req.requested_capability || "chat"}
                        </td>
                        <td className="py-3 px-4">
                          <StatusBadge status={req.status} size="sm" />
                        </td>
                        <td className="py-3 px-4 text-zinc-300">
                          {req.total_latency_ms != null
                            ? `${req.total_latency_ms.toFixed(0)} ms`
                            : "N/A"}
                        </td>
                        <td className="py-3 px-4">
                          {isFallback ? (
                            <span className="text-amber-400 font-semibold">Yes</span>
                          ) : (
                            <span className="text-zinc-500">No</span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedRequest(req);
                            }}
                            className="text-[11px] text-zinc-400 hover:text-zinc-200 underline"
                          >
                            Inspect
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>

      {/* Modal Detail */}
      <RequestDetailModal
        request={selectedRequest}
        onClose={() => setSelectedRequest(null)}
      />
    </div>
  );
}
