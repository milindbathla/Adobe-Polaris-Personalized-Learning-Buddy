import { cn } from "@/lib/cn";

/** Small level bars that dance while `on` (listening or speaking). Decoration only; the words say what is happening. */
export function EqBars({ on, count = 3, className }: { on: boolean; count?: number; className?: string }) {
  return (
    <span aria-hidden data-on={on} className={cn("eq-bars inline-flex h-3 items-center gap-0.5", className)}>
      {Array.from({ length: count }, (_, i) => <i key={i} />)}
    </span>
  );
}
