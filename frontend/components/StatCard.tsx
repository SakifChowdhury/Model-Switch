import React from "react";

interface StatCardProps {
  label: string;
  value: string | number;
  subValue?: string;
  icon?: React.ReactNode;
  indicator?: "success" | "warning" | "danger" | "neutral";
}

export function StatCard({
  label,
  value,
  subValue,
  icon,
  indicator = "neutral",
}: StatCardProps) {
  let indicatorBorder = "border-zinc-800";
  if (indicator === "success") indicatorBorder = "border-zinc-800 hover:border-emerald-800/60";
  if (indicator === "warning") indicatorBorder = "border-zinc-800 hover:border-amber-800/60";
  if (indicator === "danger") indicatorBorder = "border-zinc-800 hover:border-rose-800/60";

  return (
    <div
      className={`bg-zinc-900/60 border ${indicatorBorder} rounded-lg p-4 transition-all duration-150 backdrop-blur-sm shadow-sm`}
    >
      <div className="flex items-center justify-between text-zinc-400 mb-2">
        <span className="text-xs font-medium uppercase tracking-wider text-zinc-400 font-mono">
          {label}
        </span>
        {icon && <div className="text-zinc-500">{icon}</div>}
      </div>
      <div className="flex items-baseline gap-2">
        <span className="text-2xl font-semibold tracking-tight text-zinc-100 font-mono">
          {value}
        </span>
        {subValue && (
          <span className="text-xs text-zinc-400 font-mono">{subValue}</span>
        )}
      </div>
    </div>
  );
}
