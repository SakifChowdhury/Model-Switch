"use client";

import React, { useEffect, useState, useMemo } from "react";
import { getRecentRequests } from "@/lib/api/requests";
import { RoutingRequestRead } from "@/types";
import { StatusBadge } from "@/components/StatusBadge";
import { LoadingSkeleton } from "@/components/LoadingSkeleton";
import { ErrorState } from "@/components/ErrorState";
import { EmptyState } from "@/components/EmptyState";
import { RequestDetailModal } from "@/components/RequestDetailModal";
import {
  History,
  RefreshCw,
  Search,
  Filter,
  ShieldAlert,
  ArrowRight,
  Zap,
} from "lucide-react";

export default function RequestsPage() {
  const [requests, setRequests] = useState<RoutingRequestRead[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Filters
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "success" | "fallback" | "failed">("all");

  // Selected item for detail inspection modal
  const [selectedRequest, setSelectedRequest] = useState<RoutingRequestRead | null>(null);

  const fetchRequests = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getRecentRequests(100, 0);
      setRequests(data);
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to fetch routing request history"
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const t = setTimeout(() => {
      void fetchRequests();
    }, 0);
    return () => clearTimeout(t);
  }, []);

  const filteredRequests = useMemo(() => {
    return requests.filter((r) => {
      // Search by ID or model ID
      const q = search.toLowerCase();
      const matchesSearch =
        !search ||
        r.id.toLowerCase().includes(q) ||
        (r.winning_model_id && r.winning_model_id.toLowerCase().includes(q)) ||
        (r.requested_capability && r.requested_capability.toLowerCase().includes(q));

      if (!matchesSearch) return false;

      // Status filter
      if (statusFilter !== "all") {
        if (statusFilter === "success" && r.status !== "success") return false;
        if (statusFilter === "fallback" && r.status !== "fallback") return false;
        if (
          statusFilter === "failed" &&
          (r.status === "success" || r.status === "fallback")
        ) {
          return false;
        }
      }

      return true;
    });
  }, [requests, search, statusFilter]);

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b border-zinc-800 pb-4">
        <div>
          <div className="flex items-center gap-2">
            <History className="w-5 h-5 text-indigo-400" />
            <h1 className="text-xl font-semibold text-zinc-100 font-mono">
              Telemetry & Audit Logs
            </h1>
          </div>
          <p className="text-xs text-zinc-400 mt-1">
            Inference routing requests, failover traces, token consumption, and latency metrics.
          </p>
        </div>
        <button
          onClick={fetchRequests}
          disabled={loading}
          className="inline-flex items-center gap-2 px-3 py-1.5 text-xs font-mono font-medium text-zinc-300 bg-zinc-900 border border-zinc-750 hover:bg-zinc-800 rounded transition-colors self-start sm:self-auto disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* Filter Bar */}
      <div className="flex flex-col sm:flex-row gap-3 bg-zinc-900/60 p-3 rounded-lg border border-zinc-800">
        <div className="relative flex-1">
          <Search className="w-3.5 h-3.5 absolute left-3 top-2.5 text-zinc-500" />
          <input
            type="text"
            placeholder="Search by request ID, model, capability..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full pl-8 pr-3 py-1.5 text-xs bg-zinc-950 border border-zinc-800 rounded text-zinc-200 placeholder-zinc-500 focus:outline-none focus:border-zinc-600 font-mono"
          />
        </div>

        <div className="flex items-center gap-2 sm:w-48">
          <Filter className="w-3.5 h-3.5 text-zinc-500 shrink-0" />
          <select
            value={statusFilter}
            onChange={(e) =>
              setStatusFilter(e.target.value as "all" | "success" | "fallback" | "failed")
            }
            className="w-full py-1.5 px-2 text-xs bg-zinc-950 border border-zinc-800 rounded text-zinc-300 focus:outline-none focus:border-zinc-600 font-mono"
          >
            <option value="all">All Outcomes</option>
            <option value="success">Success Only</option>
            <option value="fallback">Fallback Only</option>
            <option value="failed">Failed Only</option>
          </select>
        </div>
      </div>

      {/* Main Content */}
      {loading ? (
        <LoadingSkeleton rows={8} className="h-10 w-full" />
      ) : error ? (
        <ErrorState message={error} onRetry={fetchRequests} />
      ) : filteredRequests.length === 0 ? (
        <EmptyState
          title="No Requests Found"
          description={
            requests.length === 0
              ? "No routing requests have been recorded yet. Test the router using the Playground."
              : "No requests match the current search filter."
          }
        />
      ) : (
        <div className="bg-zinc-900/40 border border-zinc-800 rounded-lg overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-zinc-900/80 text-zinc-400 font-mono uppercase text-[11px] tracking-wider border-b border-zinc-800">
                <tr>
                  <th className="py-3 px-4">Timestamp</th>
                  <th className="py-3 px-4">Request ID</th>
                  <th className="py-3 px-4">Capability</th>
                  <th className="py-3 px-4">Selected Model</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4 text-right">Latency</th>
                  <th className="py-3 px-4 text-right">Tokens</th>
                  <th className="py-3 px-4 text-center">Attempts</th>
                  <th className="py-3 px-4 text-right">Inspect</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/60 font-mono">
                {filteredRequests.map((req) => {
                  const isFallback =
                    req.status === "fallback" ||
                    (req.attempts && req.attempts.length > 1);
                  const attemptCount = req.attempts?.length || 1;

                  return (
                    <tr
                      key={req.id}
                      onClick={() => setSelectedRequest(req)}
                      className="hover:bg-zinc-800/30 transition-colors cursor-pointer"
                    >
                      <td className="py-3.5 px-4 text-zinc-400 whitespace-nowrap">
                        {new Date(req.created_at).toLocaleTimeString([], {
                          hour: "2-digit",
                          minute: "2-digit",
                          second: "2-digit",
                        })}
                      </td>
                      <td
                        className="py-3.5 px-4 text-zinc-300 max-w-[130px] truncate"
                        title={req.id}
                      >
                        {req.id}
                      </td>
                      <td className="py-3.5 px-4 text-zinc-400 capitalize">
                        {req.requested_capability || "general"}
                      </td>
                      <td className="py-3.5 px-4 text-zinc-200 font-medium">
                        {req.winning_model_id || "None"}
                      </td>
                      <td className="py-3.5 px-4">
                        <StatusBadge status={req.status} size="sm" />
                      </td>
                      <td className="py-3.5 px-4 text-right text-zinc-300">
                        {req.total_latency_ms != null
                          ? `${req.total_latency_ms.toFixed(0)} ms`
                          : "—"}
                      </td>
                      <td className="py-3.5 px-4 text-right text-zinc-400">
                        {req.total_tokens != null ? req.total_tokens : "—"}
                      </td>
                      <td className="py-3.5 px-4 text-center">
                        {isFallback ? (
                          <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-amber-950/60 text-amber-300 border border-amber-800">
                            <ShieldAlert className="w-2.5 h-2.5" />
                            {attemptCount} attempts
                          </span>
                        ) : (
                          <span className="text-zinc-500 text-[11px]">1 (Direct)</span>
                        )}
                      </td>
                      <td className="py-3.5 px-4 text-right">
                        <span className="inline-flex items-center text-zinc-500 hover:text-zinc-200">
                          <ArrowRight className="w-3.5 h-3.5" />
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Inspect Detail Modal */}
      {selectedRequest && (
        <RequestDetailModal
          request={selectedRequest}
          onClose={() => setSelectedRequest(null)}
        />
      )}
    </div>
  );
}
