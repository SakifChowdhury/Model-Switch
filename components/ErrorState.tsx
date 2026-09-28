import React from "react";
import { AlertCircle, RefreshCw } from "lucide-react";

interface ErrorStateProps {
  title?: string;
  message?: string;
  code?: string;
  onRetry?: () => void;
  className?: string;
}

export function ErrorState({
  title = "Failed to load data",
  message = "An error occurred while connecting to the router backend.",
  code,
  onRetry,
  className = "",
}: ErrorStateProps) {
  return (
    <div
      className={`border border-rose-900/50 bg-rose-950/20 rounded-lg p-5 flex flex-col items-start gap-3 ${className}`}
    >
      <div className="flex items-center gap-2.5 text-rose-300">
        <AlertCircle className="w-5 h-5 flex-shrink-0 text-rose-400" />
        <h4 className="text-sm font-semibold text-rose-200">{title}</h4>
      </div>
      <p className="text-xs text-rose-300/80 font-mono leading-relaxed">{message}</p>
      {code && (
        <span className="text-[11px] font-mono bg-rose-950 text-rose-400 px-2 py-0.5 rounded border border-rose-800">
          code: {code}
        </span>
      )}
      {onRetry && (
        <button
          onClick={onRetry}
          className="mt-1 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-rose-200 bg-rose-900/60 hover:bg-rose-900 border border-rose-700/60 rounded transition-colors"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          Retry Request
        </button>
      )}
    </div>
  );
}
