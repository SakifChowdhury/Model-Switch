import React from "react";

interface StatusBadgeProps {
  status: "healthy" | "degraded" | "unhealthy" | "active" | "inactive" | "error" | "success" | "failed" | "fallback" | "skipped" | string;
  className?: string;
  size?: "sm" | "md";
}

export function StatusBadge({ status, className = "", size = "md" }: StatusBadgeProps) {
  const safeStatus = status || "unknown";
  const norm = safeStatus.toLowerCase();

  let colors = "bg-zinc-800 text-zinc-300 border-zinc-700";
  let dotColor = "bg-zinc-400";
  const label = safeStatus;

  if (norm === "healthy" || norm === "active" || norm === "success") {
    colors = "bg-emerald-950/50 text-emerald-300 border-emerald-800/60";
    dotColor = "bg-emerald-400";
  } else if (norm === "degraded" || norm === "fallback") {
    colors = "bg-amber-950/50 text-amber-300 border-amber-800/60";
    dotColor = "bg-amber-400";
  } else if (norm === "unhealthy" || norm === "error" || norm === "failed") {
    colors = "bg-rose-950/50 text-rose-300 border-rose-800/60";
    dotColor = "bg-rose-400";
  } else if (norm === "skipped" || norm === "inactive") {
    colors = "bg-zinc-900 text-zinc-400 border-zinc-800";
    dotColor = "bg-zinc-500";
  }

  const sizeClasses = size === "sm" ? "px-2 py-0.5 text-xs" : "px-2.5 py-1 text-xs";

  return (
    <span
      className={`inline-flex items-center gap-1.5 font-mono font-medium rounded-md border ${colors} ${sizeClasses} ${className}`}
    >
      <span className={`w-1.5 h-1.5 rounded-full ${dotColor}`} />
      <span className="capitalize">{label}</span>
    </span>
  );
}
