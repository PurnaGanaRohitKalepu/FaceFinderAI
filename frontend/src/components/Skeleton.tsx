export function SkeletonCard() {
  return (
    <div className="animate-pulse rounded-xl border border-slate-200 bg-white p-5 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="h-3 w-24 rounded bg-slate-200 dark:bg-zinc-800" />
      <div className="mt-3 h-7 w-16 rounded bg-slate-200 dark:bg-zinc-800" />
      <div className="mt-2 h-3 w-32 rounded bg-slate-100 dark:bg-zinc-800/60" />
    </div>
  );
}

export function SkeletonGrid({ count = 6 }: { count?: number }) {
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {Array.from({ length: count }).map((_, idx) => (
        <div
          key={idx}
          className="animate-pulse overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-zinc-800 dark:bg-zinc-900"
        >
          <div className="aspect-4/3 bg-slate-200 dark:bg-zinc-800" />
          <div className="space-y-2 p-4">
            <div className="h-4 w-3/4 rounded bg-slate-200 dark:bg-zinc-800" />
            <div className="h-3 w-1/2 rounded bg-slate-100 dark:bg-zinc-800/60" />
          </div>
        </div>
      ))}
    </div>
  );
}
