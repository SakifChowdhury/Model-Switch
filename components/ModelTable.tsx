"use client";

import React, { useState } from "react";
import { Model } from "@/types";
import { StatusBadge } from "./StatusBadge";
import { enableModel, disableModel, resetModelCircuit } from "@/lib/api/models";
import { Power, RotateCcw, AlertTriangle } from "lucide-react";

interface ModelTableProps {
  models: Model[];
  onModelUpdated?: (updated: Model) => void;
  compact?: boolean;
}

export function ModelTable({
  models,
  onModelUpdated,
  compact = false,
}: ModelTableProps) {
  const [actionLoadingId, setActionLoadingId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function handleToggleEnabled(model: Model) {
    setActionLoadingId(model.id);
    setErrorMsg(null);
    try {
      const updated = model.is_enabled
        ? await disableModel(model.id)
        : await enableModel(model.id);
      onModelUpdated?.(updated);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to toggle model state");
    } finally {
      setActionLoadingId(null);
    }
  }

  async function handleResetCircuit(model: Model) {
    setActionLoadingId(model.id);
    setErrorMsg(null);
    try {
      const updated = await resetModelCircuit(model.id);
      onModelUpdated?.(updated);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to reset circuit breaker");
    } finally {
      setActionLoadingId(null);
    }
  }

  return (
    <div className="w-full">
      {errorMsg && (
        <div className="mb-3 text-xs font-mono text-rose-300 bg-rose-950/40 border border-rose-900/50 p-2.5 rounded flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 text-rose-400 flex-shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      <div className="border border-zinc-800 rounded-lg overflow-hidden bg-zinc-900/40">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-zinc-900/80 border-b border-zinc-800 text-zinc-400 font-mono uppercase text-[11px] tracking-wider">
              <tr>
                <th className="py-3 px-4">Model</th>
                <th className="py-3 px-4">Provider</th>
                <th className="py-3 px-4">Capabilities</th>
                <th className="py-3 px-4">Priority</th>
                <th className="py-3 px-4">Health</th>
                <th className="py-3 px-4">Latency</th>
                {!compact && <th className="py-3 px-4">Success Rate</th>}
                <th className="py-3 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/60 font-mono">
              {models.map((model) => {
                const total = model.total_requests || 0;
                const success = model.successful_requests || 0;
                const successRate = total > 0 ? ((success / total) * 100).toFixed(1) + "%" : "N/A";
                const isCircuitOpen = model.health_status === "unhealthy";
                const isLoading = actionLoadingId === model.id;

                return (
                  <tr
                    key={model.id}
                    className="hover:bg-zinc-800/30 transition-colors"
                  >
                    {/* Model Details */}
                    <td className="py-3.5 px-4">
                      <div className="font-semibold text-zinc-100">
                        {model.display_name}
                      </div>
                      <div className="text-[11px] text-zinc-400 font-mono">
                        {model.model_id}
                      </div>
                    </td>

                    {/* Provider */}
                    <td className="py-3.5 px-4">
                      <span className="capitalize px-2 py-0.5 rounded bg-zinc-800 border border-zinc-700/60 text-zinc-300 text-[11px]">
                        {model.provider?.display_name || model.provider?.name || "Unknown"}
                      </span>
                    </td>

                    {/* Capabilities */}
                    <td className="py-3.5 px-4">
                      <div className="flex flex-wrap gap-1 max-w-xs">
                        {model.capabilities && model.capabilities.length > 0 ? (
                          model.capabilities.map((cap) => (
                            <span
                              key={cap}
                              className="px-1.5 py-0.5 rounded bg-zinc-800/80 text-zinc-400 text-[10px]"
                            >
                              {cap}
                            </span>
                          ))
                        ) : (
                          <span className="text-zinc-500 text-[11px]">None</span>
                        )}
                      </div>
                    </td>

                    {/* Priority */}
                    <td className="py-3.5 px-4 text-zinc-300">
                      <span className="font-bold">{model.priority}</span>
                      <span className="text-[10px] text-zinc-400 ml-1">
                        {model.priority === 1 ? "(1st)" : ""}
                      </span>
                    </td>

                    {/* Health Status */}
                    <td className="py-3.5 px-4">
                      <div className="flex items-center gap-1.5">
                        <StatusBadge
                          status={model.is_enabled ? model.health_status : "inactive"}
                          size="sm"
                        />
                        {!model.is_enabled && (
                          <span className="text-[10px] text-zinc-400">
                            (Disabled)
                          </span>
                        )}
                      </div>
                    </td>

                    {/* Latency */}
                    <td className="py-3.5 px-4 text-zinc-300">
                      {model.avg_latency_ms != null
                        ? `${model.avg_latency_ms.toFixed(0)} ms`
                        : "N/A"}
                    </td>

                    {/* Success Rate */}
                    {!compact && (
                      <td className="py-3.5 px-4 text-zinc-300">
                        <span>{successRate}</span>
                        {total > 0 && (
                          <span className="text-[10px] text-zinc-400 block">
                            {success}/{total} reqs
                          </span>
                        )}
                      </td>
                    )}

                    {/* Actions */}
                    <td className="py-3.5 px-4 text-right">
                      <div className="flex items-center justify-end gap-1.5">
                        {isCircuitOpen && (
                          <button
                            onClick={() => handleResetCircuit(model)}
                            disabled={isLoading}
                            title="Reset circuit breaker"
                            className="inline-flex items-center gap-1 px-2 py-1 text-[11px] rounded bg-amber-950/60 hover:bg-amber-900 border border-amber-800 text-amber-200 transition-colors disabled:opacity-50"
                          >
                            <RotateCcw className="w-3 h-3" />
                            <span>Reset</span>
                          </button>
                        )}

                        <button
                          onClick={() => handleToggleEnabled(model)}
                          disabled={isLoading}
                          title={model.is_enabled ? "Disable model" : "Enable model"}
                          className={`inline-flex items-center gap-1 px-2.5 py-1 text-[11px] rounded border transition-colors disabled:opacity-50 ${
                            model.is_enabled
                              ? "bg-zinc-800 hover:bg-rose-950/60 hover:text-rose-200 hover:border-rose-900 border-zinc-700 text-zinc-300"
                              : "bg-emerald-950/60 hover:bg-emerald-900 border-emerald-800 text-emerald-200"
                          }`}
                        >
                          <Power className="w-3 h-3" />
                          <span>{model.is_enabled ? "Disable" : "Enable"}</span>
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
