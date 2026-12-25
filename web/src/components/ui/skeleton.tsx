import { cn } from "@/lib/cn";

/** One wireframe block: the shape of content that is still loading. */
export function Skeleton({ className }: { className?: string }) {
  return <span aria-hidden className={cn("sweep block rounded-lg bg-hover", className)} />;
}

/** Wireframes in the shape of what each screen shows, so the page does not jump when the data arrives. */
export function ListSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div className="grid gap-2">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex items-center gap-3 rounded-2xl border border-line bg-surface p-3.5">
          <Skeleton className="size-9 shrink-0 rounded-xl" />
          <div className="grid flex-1 gap-1.5"><Skeleton className="h-3.5 w-2/5" /><Skeleton className="h-3 w-3/4" /></div>
          <Skeleton className="h-3 w-12" />
        </div>
      ))}
    </div>
  );
}

export function CardGridSkeleton({ cards = 4 }: { cards?: number }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {Array.from({ length: cards }, (_, i) => (
        <div key={i} className="grid gap-3 rounded-2xl border border-line bg-surface p-4">
          <div className="flex justify-between"><Skeleton className="h-7 w-16" /><Skeleton className="size-9 rounded-xl" /></div>
          <Skeleton className="h-3 w-3/4" /><Skeleton className="h-3 w-1/2" /><Skeleton className="mt-2 h-2 w-full rounded-full" />
        </div>
      ))}
    </div>
  );
}

export function TableSkeleton({ rows = 6, cols = 4 }: { rows?: number; cols?: number }) {
  return (
    <div className="overflow-hidden rounded-2xl border border-line bg-surface">
      <div className="flex gap-4 border-b border-line bg-fill px-4 py-3">{Array.from({ length: cols }, (_, i) => <Skeleton key={i} className="h-3 flex-1" />)}</div>
      {Array.from({ length: rows }, (_, r) => (
        <div key={r} className="flex gap-4 border-b border-fill px-4 py-3.5 last:border-0">
          {Array.from({ length: cols }, (_, c) => <Skeleton key={c} className={cn("h-3.5 flex-1", c === 0 && "flex-[2]")} />)}
        </div>
      ))}
    </div>
  );
}

export function DetailSkeleton() {
  return (
    <div className="grid gap-3 rounded-2xl border border-line bg-surface p-5">
      <Skeleton className="h-6 w-1/3" />
      <div className="flex gap-2"><Skeleton className="h-8 w-28 rounded-full" /><Skeleton className="h-8 w-28 rounded-full" /></div>
      <Skeleton className="h-3 w-full" /><Skeleton className="h-3 w-11/12" /><Skeleton className="h-3 w-4/5" /><Skeleton className="h-40 w-full rounded-xl" />
    </div>
  );
}

/** A whole page: title, the tab bar and a content area of the given shape. */
export function PageSkeleton({ tabs = 0, body = "list" }: { tabs?: number; body?: "list" | "cards" | "table" | "detail" | "split" }) {
  return (
    <div role="status" aria-busy="true" className="grid gap-5">
      <span className="sr-only">Loading</span>
      <Skeleton className="h-9 w-72" />
      {tabs > 0 && <div className="flex gap-2">{Array.from({ length: tabs }, (_, i) => <Skeleton key={i} className="h-9 w-28 rounded-full" />)}</div>}
      {body === "list" && <ListSkeleton />}
      {body === "cards" && <><CardGridSkeleton /><ListSkeleton rows={3} /></>}
      {body === "table" && <TableSkeleton />}
      {body === "detail" && <DetailSkeleton />}
      {body === "split" && <div className="grid gap-4 xl:grid-cols-[230px_minmax(0,1fr)]"><ListSkeleton rows={4} /><DetailSkeleton /></div>}
    </div>
  );
}
