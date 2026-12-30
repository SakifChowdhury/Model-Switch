"use client";

import React, { useEffect, useState } from "react";
import {
  Send,
  Loader2,
  Sparkles,
  Sliders,
  Check,
  Zap,
  Clock,
  Layers,
  AlertTriangle,
  RotateCcw,
} from "lucide-react";
import { getModels } from "@/lib/api/models";
import { sendChatCompletion } from "@/lib/api/router";
import { Model, RouterRequest, RouterResponse } from "@/types";
import { FallbackChain } from "@/components/FallbackChain";
import { StatusBadge } from "@/components/StatusBadge";
import { ErrorState } from "@/components/ErrorState";

const CAPABILITY_OPTIONS = [
  { id: "chat", label: "Chat" },
  { id: "fast", label: "Fast" },
  { id: "coding", label: "Coding" },
  { id: "reasoning", label: "Reasoning" },
  { id: "general", label: "General" },
  { id: "vision", label: "Vision" },
];

export default function PlaygroundPage() {
  const [models, setModels] = useState<Model[]>([]);
  const [loadingModels, setLoadingModels] = useState(true);

  // Form states
  const [prompt, setPrompt] = useState(
    "Explain what an AI model router is in two concise sentences."
  );
  const [selectedModel, setSelectedModel] = useState<string>("auto");
  const [selectedCapabilities, setSelectedCapabilities] = useState<string[]>([
    "chat",
  ]);
  const [temperature, setTemperature] = useState<number>(0.2);
  const [maxTokens, setMaxTokens] = useState<number>(512);

  // Submission & Response states
  const [sending, setSending] = useState(false);
  const [response, setResponse] = useState<RouterResponse | null>(null);
  const [error, setError] = useState<{
    message: string;
    code?: string;
    status?: number;
  } | null>(null);

  useEffect(() => {
    async function fetchModels() {
      try {
        const data = await getModels({ enabled_only: true });
        setModels(data);
      } catch {
        // Fallback gracefully
      } finally {
        setLoadingModels(false);
      }
    }
    fetchModels();
  }, []);

  function toggleCapability(capId: string) {
    setSelectedCapabilities((prev) =>
      prev.includes(capId) ? prev.filter((c) => c !== capId) : [...prev, capId]
    );
  }

  async function handleSend(e: React.FormEvent) {
    e.preventDefault();
    if (!prompt.trim() || sending) return;

    setSending(true);
    setError(null);
    setResponse(null);

    const payload: RouterRequest = {
      messages: [{ role: "user", content: prompt.trim() }],
      temperature,
      max_tokens: maxTokens,
      metadata: {
        client: "ModelRouter-Playground",
        source: "web-dashboard",
      },
    };

    if (selectedModel !== "auto") {
      payload.model = selectedModel;
    } else if (selectedCapabilities.length > 0) {
      payload.required_capabilities = selectedCapabilities;
    }

    try {
      const result = await sendChatCompletion(payload);
      setResponse(result);
    } catch (err: unknown) {
      const apiErr = err as { message?: string; status?: number; code?: string };
      let friendlyMessage = apiErr?.message || "Failed to execute request";

      if (apiErr?.status === 401) {
        friendlyMessage =
          "Authentication Error (401): Provider rejected credentials. Ensure provider API key is set in environment.";
      } else if (apiErr?.status === 429) {
        friendlyMessage =
          "Rate Limit Exceeded (429): Selected provider is rate limited and no alternative fallback succeeded.";
      } else if (apiErr?.status === 503) {
        friendlyMessage =
          "Service Unavailable (503): No healthy or eligible models matched the routing criteria.";
      } else if (apiErr?.status === 500) {
        friendlyMessage =
          "Internal Server Error (500): The router encountered an unexpected error.";
      }

      setError({
        message: friendlyMessage,
        code: apiErr?.code || `HTTP_${apiErr?.status || 0}`,
        status: apiErr?.status,
      });
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="space-y-6 max-w-5xl">
      {/* Header */}
      <div className="border-b border-zinc-800 pb-4">
        <h1 className="text-xl font-mono font-bold tracking-tight text-zinc-100 flex items-center gap-2">
          <span>ROUTER PLAYGROUND</span>
          <span className="text-xs px-2 py-0.5 rounded bg-zinc-800 border border-zinc-700 text-zinc-400 font-normal">
            Interactive Test Console
          </span>
        </h1>
        <p className="text-xs font-mono text-zinc-400 mt-1">
          Dispatch requests to test model selection, capability matching, and cross-provider failover.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left Column: Request Configuration & Prompt Input */}
        <div className="lg:col-span-6 space-y-5">
          <form onSubmit={handleSend} className="space-y-5">
            {/* Model & Routing Mode Selection */}
            <div className="bg-zinc-900/50 border border-zinc-800 rounded-lg p-4 space-y-4 font-mono text-xs">
              <div className="text-[11px] font-bold uppercase tracking-wider text-zinc-400 flex items-center justify-between">
                <span>Routing Configuration</span>
                <Sliders className="w-3.5 h-3.5 text-zinc-500" />
              </div>

              {/* Model selection */}
              <div>
                <label className="text-[11px] text-zinc-400 block mb-1.5 font-semibold">
                  Target Model
                </label>
                <select
                  value={selectedModel}
                  onChange={(e) => setSelectedModel(e.target.value)}
                  className="w-full bg-zinc-950 border border-zinc-800 rounded px-3 py-2 text-zinc-200 focus:outline-none focus:border-zinc-600 transition-colors"
                >
                  <option value="auto">
                    Auto-Route (Capability & Priority Based)
                  </option>
                  {models.map((m) => (
                    <option key={m.id} value={m.model_id}>
                      {m.provider?.name?.toUpperCase()} — {m.display_name} ({m.model_id})
                    </option>
                  ))}
                </select>
              </div>

              {/* Capability Requirements (visible when auto-routing) */}
              {selectedModel === "auto" && (
                <div>
                  <label className="text-[11px] text-zinc-400 block mb-1.5 font-semibold">
                    Required Capabilities
                  </label>
                  <div className="flex flex-wrap gap-1.5">
                    {CAPABILITY_OPTIONS.map((cap) => {
                      const isSelected = selectedCapabilities.includes(cap.id);
                      return (
                        <button
                          key={cap.id}
                          type="button"
                          onClick={() => toggleCapability(cap.id)}
                          className={`px-2.5 py-1 rounded text-xs transition-colors flex items-center gap-1 border ${
                            isSelected
                              ? "bg-zinc-800 border-zinc-600 text-zinc-100 font-semibold"
                              : "bg-zinc-950/60 border-zinc-800/80 text-zinc-400 hover:text-zinc-300"
                          }`}
                        >
                          {isSelected && <Check className="w-3 h-3 text-emerald-400" />}
                          <span>{cap.label}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Temperature and Max Tokens */}
              <div className="grid grid-cols-2 gap-4 pt-1">
                <div>
                  <div className="flex justify-between text-[11px] text-zinc-400 mb-1">
                    <span>Temperature</span>
                    <span className="text-zinc-200 font-semibold">{temperature}</span>
                  </div>
                  <input
                    type="range"
                    min="0"
                    max="1.0"
                    step="0.05"
                    value={temperature}
                    onChange={(e) => setTemperature(parseFloat(e.target.value))}
                    className="w-full accent-emerald-500 bg-zinc-800"
                  />
                </div>

                <div>
                  <div className="flex justify-between text-[11px] text-zinc-400 mb-1">
                    <span>Max Tokens</span>
                    <span className="text-zinc-200 font-semibold">{maxTokens}</span>
                  </div>
                  <input
                    type="number"
                    min="1"
                    max="4096"
                    value={maxTokens}
                    onChange={(e) => setMaxTokens(parseInt(e.target.value, 10) || 512)}
                    className="w-full bg-zinc-950 border border-zinc-800 rounded px-2.5 py-1 text-zinc-200 text-xs"
                  />
                </div>
              </div>
            </div>

            {/* Prompt Input */}
            <div className="bg-zinc-900/50 border border-zinc-800 rounded-lg p-4 space-y-3 font-mono text-xs">
              <label className="text-[11px] font-bold uppercase tracking-wider text-zinc-400 block">
                User Prompt
              </label>
              <textarea
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                rows={5}
                placeholder="Enter prompt to send through the model router..."
                className="w-full bg-zinc-950 border border-zinc-800 rounded p-3 text-zinc-200 text-xs focus:outline-none focus:border-zinc-600 transition-colors leading-relaxed resize-none"
              />

              <div className="flex items-center justify-between pt-1">
                <span className="text-[11px] text-zinc-500">
                  Endpoint: POST /api/v1/chat/completions
                </span>
                <button
                  type="submit"
                  disabled={sending || !prompt.trim()}
                  className="inline-flex items-center gap-2 px-4 py-2 rounded bg-emerald-600 hover:bg-emerald-500 text-zinc-950 font-bold text-xs transition-colors disabled:opacity-50 shadow-sm"
                >
                  {sending ? (
                    <>
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      <span>Routing...</span>
                    </>
                  ) : (
                    <>
                      <Send className="w-3.5 h-3.5" />
                      <span>Send Request</span>
                    </>
                  )}
                </button>
              </div>
            </div>
          </form>
        </div>

        {/* Right Column: Normalized Output & Fallback Chain */}
        <div className="lg:col-span-6 space-y-5">
          {error && (
            <ErrorState
              title="Routing Failure"
              message={error.message}
              code={error.code}
            />
          )}

          {sending && (
            <div className="bg-zinc-900/40 border border-zinc-800/80 rounded-lg p-6 font-mono text-xs text-center space-y-3">
              <Loader2 className="w-6 h-6 animate-spin text-emerald-400 mx-auto" />
              <div className="text-zinc-200 font-semibold">
                Dispatching request across providers...
              </div>
              <p className="text-[11px] text-zinc-400 max-w-xs mx-auto">
                Evaluating candidate eligibility, health status, and executing fallback chain if necessary.
              </p>
            </div>
          )}

          {response && !sending && (
            <div className="space-y-4 font-mono">
              {/* Response Telemetry Ribbon */}
              <div className="bg-zinc-900/60 border border-zinc-800 rounded-lg p-4 space-y-3">
                <div className="flex items-center justify-between border-b border-zinc-800/80 pb-2.5">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-bold uppercase tracking-wider text-zinc-300">
                      Response Telemetry
                    </span>
                    <StatusBadge status={response.status} size="sm" />
                  </div>
                  <span className="text-[11px] text-zinc-400">
                    ID: {response.request_id.slice(0, 8)}...
                  </span>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                  <div>
                    <div className="text-[10px] text-zinc-400">Provider</div>
                    <div className="text-zinc-100 font-semibold capitalize">
                      {response.provider}
                    </div>
                  </div>

                  <div>
                    <div className="text-[10px] text-zinc-400">Model Used</div>
                    <div className="text-zinc-100 font-semibold truncate">
                      {response.model_id}
                    </div>
                  </div>

                  <div>
                    <div className="text-[10px] text-zinc-400">Latency</div>
                    <div className="text-emerald-400 font-semibold">
                      {response.latency_ms.toFixed(0)} ms
                    </div>
                  </div>

                  <div>
                    <div className="text-[10px] text-zinc-400">Tokens</div>
                    <div className="text-zinc-100 font-semibold">
                      {response.usage?.total_tokens ?? "N/A"}
                    </div>
                  </div>
                </div>
              </div>

              {/* Generated Text */}
              <div className="bg-zinc-900/60 border border-zinc-800 rounded-lg p-4 space-y-2">
                <div className="text-[11px] font-bold uppercase tracking-wider text-zinc-400">
                  Generated Text
                </div>
                <div className="bg-zinc-950 p-3.5 rounded border border-zinc-800/80 text-xs text-zinc-200 leading-relaxed whitespace-pre-wrap selection:bg-zinc-700">
                  {response.generated_text || response.content}
                </div>
              </div>

              {/* Fallback Chain Visualization */}
              <div className="bg-zinc-900/60 border border-zinc-800 rounded-lg p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-bold uppercase tracking-wider text-zinc-400">
                    Fallback Chain
                  </span>
                  <span className="text-[11px] text-zinc-400">
                    Fallback Occurred:{" "}
                    <span
                      className={
                        response.fallback_occurred
                          ? "text-amber-400 font-bold"
                          : "text-zinc-300"
                      }
                    >
                      {response.fallback_occurred ? "Yes" : "No"}
                    </span>
                  </span>
                </div>
                <FallbackChain steps={response.fallback_chain} />
              </div>
            </div>
          )}

          {!response && !sending && !error && (
            <div className="border border-dashed border-zinc-800 rounded-lg p-8 text-center font-mono text-xs text-zinc-500 space-y-2">
              <Sparkles className="w-6 h-6 mx-auto text-zinc-600" />
              <div className="text-zinc-400 font-medium">Ready to Dispatch</div>
              <p className="max-w-xs mx-auto text-[11px] text-zinc-400">
                Configure your routing options and click &quot;Send Request&quot; to see real-time normalized output and fallback behavior.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
