"use client";

import React, { useEffect, useState } from "react";
import { getProviders } from "@/lib/api/providers";
import { getModels } from "@/lib/api/models";
import { Provider, Model } from "@/types";
import { StatusBadge } from "@/components/StatusBadge";
import { LoadingSkeleton } from "@/components/LoadingSkeleton";
import { ErrorState } from "@/components/ErrorState";
import { EmptyState } from "@/components/EmptyState";
import {
  Server,
  ShieldCheck,
  RefreshCw,
  KeyRound,
  Cpu,
  Layers,
  Globe,
  CheckCircle2,
  AlertTriangle,
} from "lucide-react";

export default function ProvidersPage() {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [models, setModels] = useState<Model[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchData = async () => {
    setLoading(true);
    setError(null);
    try {
      const [providersData, modelsData] = await Promise.all([
        getProviders(),
        getModels().catch(() => [] as Model[]),
      ]);
      setProviders(providersData);
      setModels(modelsData);
    } catch (err: unknown) {
      setError(
        err instanceof Error
          ? err.message
          : "Failed to load provider infrastructure status"
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const t = setTimeout(() => {
      void fetchData();
    }, 0);
    return () => clearTimeout(t);
  }, []);

  // Compute model counts per provider
  const getProviderModels = (provider: Provider) => {
    return models.filter(
      (m) =>
        m.provider_id === provider.id ||
        (m.provider?.name && m.provider.name.toLowerCase() === provider.name.toLowerCase())
    );
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b border-zinc-800 pb-4">
        <div>
          <div className="flex items-center gap-2">
            <Server className="w-5 h-5 text-indigo-400" />
            <h1 className="text-xl font-semibold text-zinc-100 font-mono">
              Providers & Adapters
            </h1>
          </div>
          <p className="text-xs text-zinc-400 mt-1">
            Upstream LLM providers, adapter bindings, and backend environment configurations.
          </p>
        </div>
        <button
          onClick={fetchData}
          disabled={loading}
          className="inline-flex items-center gap-2 px-3 py-1.5 text-xs font-mono font-medium text-zinc-300 bg-zinc-900 border border-zinc-750 hover:bg-zinc-800 rounded transition-colors self-start sm:self-auto disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* Security Banner */}
      <div className="flex items-start gap-3 bg-zinc-900/60 border border-zinc-800 p-4 rounded-lg">
        <KeyRound className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
        <div className="text-xs space-y-1">
          <p className="font-semibold text-zinc-200">
            Credential Management Security Policy
          </p>
          <p className="text-zinc-400 leading-relaxed">
            Credentials are managed through server environment variables (e.g.{" "}
            <code className="text-zinc-300 bg-zinc-800 px-1 py-0.5 rounded font-mono">
              GROQ_API_KEY
            </code>
            ,{" "}
            <code className="text-zinc-300 bg-zinc-800 px-1 py-0.5 rounded font-mono">
              GEMINI_API_KEY
            </code>
            ). The frontend communicates exclusively through safe backend routing endpoints. API keys are never exposed in browser payloads or database records.
          </p>
        </div>
      </div>

      {/* Main Content */}
      {loading ? (
        <LoadingSkeleton rows={4} className="h-28 w-full" />
      ) : error ? (
        <ErrorState message={error} onRetry={fetchData} />
      ) : providers.length === 0 ? (
        <EmptyState
          title="No Providers Configured"
          description="No upstream LLM providers have been registered in the database."
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {providers.map((p) => {
            const providerModels = getProviderModels(p);
            const activeModels = providerModels.filter((m) => m.is_enabled);
            const isOnline = p.status === "active";

            return (
              <div
                key={p.id}
                className="bg-zinc-900/50 border border-zinc-800 rounded-lg p-5 flex flex-col justify-between space-y-4 hover:border-zinc-700/60 transition-colors"
              >
                <div>
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <Layers className="w-4 h-4 text-zinc-400" />
                      <h3 className="font-semibold text-zinc-100 text-sm">
                        {p.display_name || p.name}
                      </h3>
                    </div>
                    <StatusBadge status={p.status} size="sm" />
                  </div>
                  <div className="mt-1 text-[11px] font-mono text-zinc-500">
                    slug: {p.name}
                  </div>

                  <div className="mt-4 pt-3 border-t border-zinc-800/80 space-y-2 text-xs font-mono">
                    <div className="flex justify-between items-center text-zinc-400">
                      <span>Adapter</span>
                      <span className="text-zinc-300 px-1.5 py-0.5 rounded bg-zinc-800/80 text-[11px]">
                        {p.adapter_type}
                      </span>
                    </div>

                    <div className="flex justify-between items-center text-zinc-400">
                      <span>Models Registered</span>
                      <span className="inline-flex items-center gap-1 text-zinc-300">
                        <Cpu className="w-3.5 h-3.5 text-zinc-500" />
                        {providerModels.length} ({activeModels.length} enabled)
                      </span>
                    </div>

                    <div className="flex justify-between items-center text-zinc-400">
                      <span>Environment Key</span>
                      <span className="text-zinc-400 text-[11px]">
                        {p.api_key_env_var}
                      </span>
                    </div>

                    {p.base_url && (
                      <div className="flex justify-between items-center text-zinc-400">
                        <span>Base URL</span>
                        <span className="text-zinc-400 text-[11px] truncate max-w-[160px]" title={p.base_url}>
                          {p.base_url}
                        </span>
                      </div>
                    )}
                  </div>
                </div>

                {/* Footer security tag */}
                <div className="pt-3 border-t border-zinc-800/80 text-xs flex items-center justify-between text-zinc-500">
                  <span className="inline-flex items-center gap-1 text-zinc-400 font-mono text-[11px]">
                    <ShieldCheck className="w-3.5 h-3.5" />
                    Key via server env
                  </span>
                  <span className="text-[10px] font-mono text-zinc-400">
                    {isOnline ? "Runtime Active" : "Disabled"}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
