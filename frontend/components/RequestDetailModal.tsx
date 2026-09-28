import React from "react";
import { X, Clock, Layers, Zap, Hash } from "lucide-react";
import { RoutingRequestRead } from "@/types";
import { StatusBadge } from "./StatusBadge";

interface RequestDetailModalProps {
  request: RoutingRequestRead | null;
  onClose: () => void;
}

export function RequestDetailModal({
  request,
  onClose,
}: RequestDetailModalProps) {
  if (!request) return null;

  const isFallback =
    request.status === "fallback" || (request.attempts && request.attempts.length > 1);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
      <div className="bg-zinc-900 border border-zinc-800 rounded-xl w-full max-w-2xl max-h-[85vh] flex flex-col shadow-2xl overflow-hidden font-mono text-xs">
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-4 border-b border-zinc-800 bg-zinc-950/60">
          <div className="flex items-center gap-2.5">
            <span className="text-zinc-400 uppercase text-[11px] font-bold tracking-wider">
              Request Details
            </span>
            <StatusBadge status={request.status} size="sm" />
          </div>
          <button
            onClick={onClose}
            className="p-1 rounded text-zinc-400 hover:text-zinc-100 hover:bg-zinc-800 transition-colors"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Content body */}
        <div className="p-5 space-y-4 overflow-y-auto">
          {/* Top metadata grid */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="bg-zinc-950/60 border border-zinc-800/80 p-3 rounded-lg">
              <div className="text-[10px] text-zinc-400 uppercase mb-1">Latency</div>
              <div className="text-sm font-semibold text-zinc-100">
                {request.total_latency_ms != null
                  ? `${request.total_latency_ms.toFixed(1)} ms`
                  : "N/A"}
              </div>
            </div>

            <div className="bg-zinc-950/60 border border-zinc-800/80 p-3 rounded-lg">
              <div className="text-[10px] text-zinc-400 uppercase mb-1">Tokens</div>
              <div className="text-sm font-semibold text-zinc-100">
                {request.total_tokens != null ? request.total_tokens : "N/A"}
              </div>
              {request.prompt_tokens != null && (
                <div className="text-[10px] text-zinc-400">
                  {request.prompt_tokens} in / {request.completion_tokens} out
                </div>
              )}
            </div>

            <div className="bg-zinc-950/60 border border-zinc-800/80 p-3 rounded-lg">
              <div className="text-[10px] text-zinc-400 uppercase mb-1">Fallback</div>
              <div className="text-sm font-semibold text-zinc-100">
                {isFallback ? (
                  <span className="text-amber-400">Yes</span>
                ) : (
                  <span className="text-zinc-400">No</span>
                )}
              </div>
            </div>

            <div className="bg-zinc-950/60 border border-zinc-800/80 p-3 rounded-lg">
              <div className="text-[10px] text-zinc-400 uppercase mb-1">Capability</div>
              <div className="text-sm font-semibold text-zinc-100 capitalize truncate">
                {request.requested_capability || "chat"}
              </div>
            </div>
          </div>

          {/* Request ID & Timestamp */}
          <div className="bg-zinc-950/40 border border-zinc-800/80 rounded-lg p-3 space-y-2 text-[11px]">
            <div className="flex justify-between items-center text-zinc-400">
              <span className="text-zinc-400">Request ID:</span>
              <span className="text-zinc-200 select-all">{request.id}</span>
            </div>
            <div className="flex justify-between items-center text-zinc-400">
              <span className="text-zinc-400">Timestamp:</span>
              <span className="text-zinc-300">
                {new Date(request.created_at).toLocaleString()}
              </span>
            </div>
          </div>

          {/* Fallback chain breakdown */}
          <div>
            <div className="text-[11px] font-bold uppercase tracking-wider text-zinc-400 mb-2">
              Execution Attempts ({request.attempts?.length || 0})
            </div>
            <div className="space-y-2">
              {request.attempts && request.attempts.length > 0 ? (
                request.attempts.map((attempt) => (
                  <div
                    key={attempt.id}
                    className={`border rounded-lg p-3 text-xs ${
                      attempt.status === "success"
                        ? "bg-emerald-950/20 border-emerald-900/40"
                        : "bg-rose-950/20 border-rose-900/40"
                    }`}
                  >
                    <div className="flex items-center justify-between mb-1">
                      <span className="font-semibold text-zinc-200">
                        Attempt #{attempt.attempt_number}
                      </span>
                      <StatusBadge status={attempt.status} size="sm" />
                    </div>

                    <div className="text-zinc-400 text-[11px]">
                      Model ID:{" "}
                      <span className="text-zinc-200">
                        {attempt.model_id || "Unassigned"}
                      </span>
                    </div>

                    {attempt.latency_ms != null && (
                      <div className="text-zinc-400 text-[11px] mt-0.5">
                        Latency:{" "}
                        <span className="text-zinc-200">
                          {attempt.latency_ms.toFixed(1)} ms
                        </span>
                      </div>
                    )}

                    {attempt.error_message && (
                      <div className="mt-2 p-2 bg-rose-950/60 border border-rose-900/50 rounded text-rose-300 text-[11px] leading-relaxed">
                        {attempt.error_code && (
                          <span className="font-bold mr-1.5">
                            {attempt.error_code}:
                          </span>
                        )}
                        {attempt.error_message}
                      </div>
                    )}
                  </div>
                ))
              ) : (
                <div className="text-zinc-500 italic p-3 text-center border border-zinc-800 rounded">
                  No execution attempts recorded for this request.
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Footer */}
        <div className="p-3 border-t border-zinc-800 bg-zinc-950/80 flex justify-end">
          <button
            onClick={onClose}
            className="px-4 py-1.5 rounded bg-zinc-800 hover:bg-zinc-700 text-zinc-200 text-xs transition-colors"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
