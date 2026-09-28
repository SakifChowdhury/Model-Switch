import React from "react";

interface LoadingSkeletonProps {
  className?: string;
  rows?: number;
}

export function LoadingSkeleton({ className = "h-6 w-full", rows = 1 }: LoadingSkeletonProps) {
  if (rows === 1) {
    return <div className={`animate-pulse bg-zinc-800/60 rounded ${className}`} />;
  }

  return (
    <div className="space-y-2.5 w-full">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className={`animate-pulse bg-zinc-800/60 rounded ${className}`} />
      ))}
    </div>
  );
}
