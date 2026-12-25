"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { notify, toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { InlineAlert } from "@/components/ui/alert";
import type { ProgressData } from "@/features/progress/types";

interface Preview {
  applied: boolean;
  version: number | null;
  valid: boolean;
  changes: string[];
  counts: Record<"coursesAdded" | "coursesRemoved" | "coursesMoved" | "blocksCreated" | "blocksMoved" | "blocksCancelled", number>;
  warnings: string[];
}

const COUNTS: [keyof Preview["counts"], string][] = [
  ["coursesAdded", "Courses added"], ["coursesRemoved", "Courses removed"], ["coursesMoved", "Courses moved"],
  ["blocksCreated", "Study blocks added"], ["blocksMoved", "Study blocks moved"], ["blocksCancelled", "Study blocks cancelled"],
];

/**
 * PROG-008 / ROAD-017: a fresh plan from the current profile and results, compared with the plan you have. Nothing is
 * saved until "Use this plan"; the planner validates the new version against the rulebook either way.
 */
export function PlanPreviewDrawer({ onClose, onApplied }: { onClose: () => void; onApplied?: () => void }) {
  const state = useApi<Preview>("/api/roadmap/preview");
  // After a chat change ("I'm away 7-13 Dec") the new plan is already committed, so a fresh plan matches it; the
  // drawer then shows that latest change (its PlanDiff) instead of a dead end.
  const latest = useApi<ProgressData>("/api/progress").data?.update;
  const [pending, setPending] = useState(false);

  async function apply() {
    setPending(true);
    try {
      const r = await api<Preview>("/api/roadmap/preview", { method: "POST", body: JSON.stringify({ confirm: true }) });
      notify(r.applied ? `Your plan is updated${r.version ? ` (v${r.version})` : ""}.` : "The planner kept your current plan.");
      onApplied?.();
      onClose();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "Couldn't update the plan. Try again.");
    } finally {
      setPending(false);
    }
  }

  const p = state.data;
  const nothing = p && !p.changes.some((c) => !/^No changes/i.test(c)) && Object.values(p.counts).every((n) => n === 0);
  return (
    <Drawer title="Compare with a fresh plan" subtitle="What the planner would change, based on your current profile and results" onClose={onClose}
      footer={p && !nothing ? (
        <>
          <Button variant="secondary" className="flex-1" onClick={onClose}>Keep my plan</Button>
          <Button variant="accent" className="flex-1" disabled={pending || !p.valid} onClick={() => void apply()}>{pending ? "Updating…" : "Use this plan"}</Button>
        </>
      ) : undefined}>
      {state.error ? <ErrorState message={state.error} onRetry={state.retry} />
        : !p ? <LoadingState label="Asking the planner" />
        : nothing ? (
          <div className="grid gap-4">
            <p className="text-sm text-sub">A fresh plan would match yours, so there is nothing new to change.</p>
            {latest && latest.changes.length > 0 && (
              <section aria-label="Latest plan change" className="grid gap-2">
                <h3 className="text-xs font-extrabold tracking-wide text-muted uppercase">Latest change{latest.version ? ` · plan v${latest.version}` : ""}</h3>
                <p className="text-sm font-semibold text-ink">{latest.summary}</p>
                <ul className="grid gap-2">
                  {latest.changes.map((c, i) => (
                    <li key={`${c.title}-${i}`} className="rounded-xl border border-line p-3 text-sm">
                      <b className="block text-ink">{c.title}</b>
                      <s className="text-muted">{c.before}</s> → <b>{c.after}</b>
                      {c.why && <p className="mt-0.5 text-[13px] text-muted">{c.why}</p>}
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
        )
        : (
          <div className="grid gap-5">
            <dl className="grid grid-cols-3 gap-2">
              {COUNTS.map(([k, label]) => (
                <div key={k} className="rounded-xl bg-fill px-3 py-2">
                  <dt className="text-xs text-muted">{label}</dt>
                  <dd className="text-lg font-extrabold text-ink tabular-nums">{p.counts[k]}</dd>
                </div>
              ))}
            </dl>
            {p.changes.length > 0 && (
              <ul className="grid list-disc gap-1 pl-5 text-sm">{p.changes.map((c) => <li key={c}>{c}</li>)}</ul>
            )}
            {!p.valid && <InlineAlert tone="error" title="This plan can’t be used">It did not pass the rulebook checks. Your current plan stays as it is.</InlineAlert>}
            {p.warnings.length > 0 && (
              <div>
                <h3 className="text-xs font-extrabold tracking-wide text-muted uppercase">Rule warnings</h3>
                <ul className="grid list-disc gap-1 pl-5 text-sm">{p.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
              </div>
            )}
          </div>
        )}
    </Drawer>
  );
}
