import React from "react";
import { CheckCircle2, XCircle, ArrowRight, CornerDownRight } from "lucide-react";
import { FallbackStep } from "@/types";

interface FallbackChainProps {
  steps: FallbackStep[];
  className?: string;
}

export function FallbackChain({ steps, className = "" }: FallbackChainProps) {
  if (!steps || steps.length === 0) {
    return (
      <div className="text-xs font-mono text-zinc-400 italic">
        No fallback steps recorded.
      </div>
    );
  }

  return (
    <div className={`space-y-2.5 font-mono text-xs ${className}`}>
      {steps.map((step, idx) => {
        const isSuccess = step.status === "success";
        const isLast = idx === steps.length - 1;

        return (
          <div key={idx} className="relative flex items-start gap-2.5">
            {/* Step Icon */}
            <div className="mt-0.5 flex-shrink-0">
              {isSuccess ? (
                <CheckCircle2 className="w-4 h-4 text-emerald-400" />
              ) : (
                <XCircle className="w-4 h-4 text-rose-400" />
              )}
            </div>

            {/* Step Info */}
            <div
              className={`flex-1 border rounded px-3 py-2 ${
                isSuccess
                  ? "bg-emerald-950/20 border-emerald-900/40 text-emerald-200"
                  : "bg-rose-950/20 border-rose-900/40 text-rose-200"
              }`}
            >
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <div className="flex items-center gap-1.5 font-semibold">
                  <span className="text-zinc-400">#{step.attempt_number}</span>
                  <span className="capitalize">{step.provider}</span>
                  <span className="text-zinc-500">/</span>
                  <span className="text-zinc-200">{step.model_id}</span>
                </div>
                <div className="flex items-center gap-3 text-[11px] text-zinc-400">
                  {step.latency_ms != null && (
                    <span>{step.latency_ms.toFixed(0)} ms</span>
                  )}
                  <span
                    className={`uppercase font-medium ${
                      isSuccess ? "text-emerald-400" : "text-rose-400"
                    }`}
                  >
                    {step.status}
                  </span>
                </div>
              </div>

              {!isSuccess && (step.error_code || step.error_message) && (
                <div className="mt-1 text-[11px] text-rose-300/90 bg-rose-950/40 rounded px-2 py-1 border border-rose-900/30">
                  {step.error_code && (
                    <span className="font-bold mr-1.5">{step.error_code}:</span>
                  )}
                  <span>{step.error_message || "Execution failed"}</span>
                </div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
