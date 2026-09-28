import React from "react";
import { Inbox } from "lucide-react";

interface EmptyStateProps {
  title?: string;
  description?: string;
  icon?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
}

export function EmptyState({
  title = "No data found",
  description = "No records match the current filters or query.",
  icon,
  action,
  className = "",
}: EmptyStateProps) {
  return (
    <div
      className={`border border-zinc-800/80 bg-zinc-900/30 rounded-lg p-8 flex flex-col items-center justify-center text-center gap-2 ${className}`}
    >
      <div className="w-10 h-10 rounded-full bg-zinc-800/60 flex items-center justify-center text-zinc-500 mb-1">
        {icon || <Inbox className="w-5 h-5" />}
      </div>
      <h4 className="text-sm font-medium text-zinc-200">{title}</h4>
      <p className="text-xs text-zinc-400 max-w-sm">{description}</p>
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}
