"use client";

import React, { useEffect, useState, useMemo } from "react";
import { getModels } from "@/lib/api/models";
import { Model } from "@/types";
import { ModelTable } from "@/components/ModelTable";
import { LoadingSkeleton } from "@/components/LoadingSkeleton";
import { ErrorState } from "@/components/ErrorState";
import { EmptyState } from "@/components/EmptyState";
import { Search, Filter, RefreshCw, Cpu, Layers, CheckCircle2 } from "lucide-react";

export default function ModelsPage() {
  const [models, setModels] = useState<Model[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Filters
  const [search, setSearch] = useState("");
  const [selectedProvider, setSelectedProvider] = useState<string>("all");
  const [selectedCapability, setSelectedCapability] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<"all" | "enabled" | "disabled">("all");

  const fetchModels = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getModels();
      setModels(data);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to fetch model registry");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const t = setTimeout(() => {
      void fetchModels();
    }, 0);
    return () => clearTimeout(t);
  }, []);

  const handleModelUpdated = (updated: Model) => {
    setModels((prev) =>
      prev.map((m) => (m.id === updated.id ? { ...m, ...updated } : m))
    );
  };

  // Derive unique providers and capabilities
  const providers = useMemo(() => {
    const map = new Map<string, string>();
    models.forEach((m) => {
      const slug = m.provider?.name || m.provider_id;
      const label = m.provider?.display_name || slug;
      if (slug) map.set(slug, label);
    });
    return Array.from(map.entries()).map(([slug, label]) => ({ slug, label }));
  }, [models]);

  const capabilities = useMemo(() => {
    const set = new Set<string>();
    models.forEach((m) => {
      if (Array.isArray(m.capabilities)) {
        m.capabilities.forEach((c) => set.add(c));
      }
    });
    return Array.from(set).sort();
  }, [models]);

  const filteredModels = useMemo(() => {
    return models.filter((m) => {
      // Search filter
      const q = search.toLowerCase();
      const matchesSearch =
        !search ||
        m.display_name.toLowerCase().includes(q) ||
        m.model_id.toLowerCase().includes(q) ||
        (m.provider?.name && m.provider.name.toLowerCase().includes(q)) ||
        (m.provider?.display_name && m.provider.display_name.toLowerCase().includes(q));

      if (!matchesSearch) return false;

      // Provider filter
      if (selectedProvider !== "all") {
        const pSlug = m.provider?.name || m.provider_id;
        if (pSlug !== selectedProvider) return false;
      }

      // Capability filter
      if (selectedCapability !== "all") {
        if (!m.capabilities || !m.capabilities.includes(selectedCapability)) {
          return false;
        }
      }

      // Status filter
      if (statusFilter === "enabled" && !m.is_enabled) return false;
      if (statusFilter === "disabled" && m.is_enabled) return false;

      return true;
    });
  }, [models, search, selectedProvider, selectedCapability, statusFilter]);

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b border-zinc-800 pb-4">
        <div>
          <div className="flex items-center gap-2">
            <Cpu className="w-5 h-5 text-indigo-400" />
            <h1 className="text-xl font-semibold text-zinc-100 font-mono">Model Registry</h1>
          </div>
          <p className="text-xs text-zinc-400 mt-1">
            Registered LLMs, provider bindings, health telemetry, and circuit breaker controls.
          </p>
        </div>
        <button
          onClick={fetchModels}
          disabled={loading}
          className="inline-flex items-center gap-2 px-3 py-1.5 text-xs font-mono font-medium text-zinc-300 bg-zinc-900 border border-zinc-750 hover:bg-zinc-800 rounded transition-colors self-start sm:self-auto disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* Filter Toolbar */}
      <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-3 bg-zinc-900/60 p-3 rounded-lg border border-zinc-800">
        {/* Search */}
        <div className="relative">
          <Search className="w-3.5 h-3.5 absolute left-3 top-2.5 text-zinc-500" />
          <input
            type="text"
            placeholder="Search models, providers..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full pl-8 pr-3 py-1.5 text-xs bg-zinc-950 border border-zinc-800 rounded text-zinc-200 placeholder-zinc-500 focus:outline-none focus:border-zinc-600 font-mono"
          />
        </div>

        {/* Provider Filter */}
        <div className="flex items-center gap-2">
          <Filter className="w-3.5 h-3.5 text-zinc-500 shrink-0" />
          <select
            value={selectedProvider}
            onChange={(e) => setSelectedProvider(e.target.value)}
            className="w-full py-1.5 px-2 text-xs bg-zinc-950 border border-zinc-800 rounded text-zinc-300 focus:outline-none focus:border-zinc-600 font-mono"
          >
            <option value="all">All Providers</option>
            {providers.map((p) => (
              <option key={p.slug} value={p.slug}>
                {p.label}
              </option>
            ))}
          </select>
        </div>

        {/* Capability Filter */}
        <div>
          <select
            value={selectedCapability}
            onChange={(e) => setSelectedCapability(e.target.value)}
            className="w-full py-1.5 px-2 text-xs bg-zinc-950 border border-zinc-800 rounded text-zinc-300 focus:outline-none focus:border-zinc-600 font-mono"
          >
            <option value="all">All Capabilities</option>
            {capabilities.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </div>

        {/* Status Filter */}
        <div>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as "all" | "enabled" | "disabled")}
            className="w-full py-1.5 px-2 text-xs bg-zinc-950 border border-zinc-800 rounded text-zinc-300 focus:outline-none focus:border-zinc-600 font-mono"
          >
            <option value="all">All Statuses</option>
            <option value="enabled">Enabled Only</option>
            <option value="disabled">Disabled Only</option>
          </select>
        </div>
      </div>

      {/* Main Content */}
      {loading ? (
        <LoadingSkeleton rows={6} className="h-10 w-full" />
      ) : error ? (
        <ErrorState message={error} onRetry={fetchModels} />
      ) : filteredModels.length === 0 ? (
        <EmptyState
          title="No Models Found"
          description={
            models.length === 0
              ? "No models have been registered in the database."
              : "No registered models match the current filter selection."
          }
        />
      ) : (
        <ModelTable
          models={filteredModels}
          onModelUpdated={handleModelUpdated}
        />
      )}
    </div>
  );
}
