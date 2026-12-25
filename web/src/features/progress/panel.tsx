import { ArrowUpRight } from "lucide-react";
import Link from "next/link";
import { Card } from "@/components/ui/card";
import { cn } from "@/lib/cn";

const corner = "grid size-[34px] shrink-0 place-items-center rounded-full border border-line-strong bg-surface text-sub hover:bg-hover";

/** Staggers the bar-grow of a list's ProgressBars (it passes --d down to the bar). Fixed strings so Tailwind sees them. */
export const stagger = (i: number) => ["[--d:0ms]", "[--d:80ms]", "[--d:160ms]", "[--d:240ms]", "[--d:320ms]", "[--d:400ms]"][Math.min(i, 5)];
/** A card's corner arrow sits in the card's top right corner. */
export const CORNER_TOP_RIGHT = "absolute top-3.5 right-3.5 z-[2]";

/** The round arrow in a card's corner, to the page behind the card; none when there is nowhere to go. */
export function Corner({ label, href, className }: { label: string; href?: string; className?: string }) {
  if (!href) return null;
  return <Link href={href} aria-label={`Open ${label}`} className={cn(corner, className)}><ArrowUpRight aria-hidden className="nudge-x size-4" /></Link>;
}

/** A report card as the design draws it: a title, a short line beside it written from the data, then the evidence. */
export function Panel({ id, title, aside, href, actions, className, children }: {
  id: string; title: string; aside?: string; href?: string; actions?: React.ReactNode; className?: string; children?: React.ReactNode;
}) {
  return (
    <Card aria-labelledby={id} className={cn("flex min-w-0 flex-col gap-4", className)}>
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-2">
        <h2 id={id} className="text-lg font-extrabold tracking-[-0.01em] text-ink">{title}</h2>
        {aside && <span className="text-[13px] text-muted">({aside})</span>}
        <span className="ml-auto flex items-center gap-2">{actions}<Corner label={title} href={href} /></span>
      </div>
      {children}
    </Card>
  );
}

/** A continuous bar with a striped remainder. */
export function Track({ value, label, color = "#3fa89b", className }: { value: number; label: string; color?: string; className?: string }) {
  return (
    <div role="progressbar" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}
      className={cn("h-2 min-w-0 overflow-hidden rounded-full", className)}
      style={{ background: `repeating-linear-gradient(90deg, ${color}55 0 2px, transparent 2px 5px)` }}>
      <div className="grow-x h-full rounded-full" style={{ width: `${value}%`, background: color }} />
    </div>
  );
}
