// Reusable skeleton loaders.

export function Skeleton({ className = "", testId }: { className?: string; testId?: string }) {
  return (
    <div
      className={`mv-skeleton rounded-md ${className}`}
      data-testid={testId}
    />
  );
}

export function SkeletonLine({ className = "", width = "100%", testId }: { className?: string; width?: string; testId?: string }) {
  return (
    <div
      className={`mv-skeleton h-4 rounded ${className}`}
      style={{ width }}
      data-testid={testId}
    />
  );
}

export function SkeletonCircle({ className = "", size = "10", testId }: { className?: string; size?: string; testId?: string }) {
  return (
    <div
      className={`mv-skeleton rounded-full w-${size} h-${size} ${className}`}
      data-testid={testId}
    />
  );
}

export function SkeletonText({ lines = 3, className = "" }: { lines?: number; className?: string }) {
  return (
    <div className={className}>
      {Array.from({ length: lines }).map((_, i) => (
        <SkeletonLine key={i} width={i === lines - 1 ? "60%" : "100%"} />
      ))}
    </div>
  );
}
