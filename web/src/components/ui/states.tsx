import Link from "next/link";
import { ROUTES } from "@/lib/constants";
import { InlineAlert } from "./alert";
import { Button } from "./button";
import { CardGridSkeleton, DetailSkeleton, ListSkeleton, TableSkeleton } from "./skeleton";

/** Loading: a wireframe in the shape of the content (list by default), announced once to screen readers. */
export function LoadingState({ label = "Loading", variant = "list" }: { label?: string; variant?: "list" | "cards" | "table" | "detail" }) {
  return (
    <div role="status" aria-busy="true" className="py-2">
      <span className="sr-only">{label}</span>
      {variant === "list" && <ListSkeleton rows={4} />}
      {variant === "cards" && <CardGridSkeleton />}
      {variant === "table" && <TableSkeleton />}
      {variant === "detail" && <DetailSkeleton />}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry: () => void }) {
  // the planner refuses to plan without a goal; a goal is optional, so this is not a failure
  if (message.includes("no goal yet")) {
    return (
      <div className="rounded-2xl border border-dashed border-disabled p-8 text-center">
        <p className="font-bold text-ink">Add a goal to get a plan</p>
        <Link href={ROUTES.addGoal} className="mt-2 inline-block text-sm font-bold text-accent underline">Add a goal</Link>
      </div>
    );
  }
  return (
    <InlineAlert tone="error" title="Something went wrong" action={<Button size="sm" onClick={onRetry}>Try again</Button>}>{message}</InlineAlert>
  );
}

export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="rounded-2xl border border-dashed border-disabled p-8 text-center">
      <p className="font-bold text-ink">{title}</p>
      {hint && <p className="mt-1 text-sm text-muted">{hint}</p>}
    </div>
  );
}

/** A feature the backend has no API for yet: honest and distinct from an error (no sample data, no retry). */
export function UnavailableState({ title = "Not available yet", message }: { title?: string; message?: string | null }) {
  return (
    <div role="status" className="rounded-2xl border border-dashed border-disabled bg-surface p-6 text-center">
      <p className="font-bold text-ink">{title}</p>
      <p className="mt-1 text-sm text-muted">{message || "The learning service doesn't provide this yet."}</p>
    </div>
  );
}
