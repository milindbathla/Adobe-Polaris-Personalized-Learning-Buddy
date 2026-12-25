"use client";

import { X } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, buttonClass } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Segmented } from "@/components/ui/segmented";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { api, ApiError } from "@/lib/api";
import { useApi } from "@/hooks/use-api";
import { APP_NAME, ASSISTANT_NAME, ROUTES } from "@/lib/constants";
import { GapsTab } from "./gaps-tab";
import { PerformanceTab } from "./performance-tab";
import { PeriodView } from "./period-view";
import type { PeriodKind, ProgressData } from "./types";
import { Banner } from "@/features/profile/banner";

/** Semester is the detailed view; Month, Year and Overall summarise the same stored records over their span. */
const PERIODS = [
  { value: "month", label: "Month" },
  { value: "semester", label: "Semester" },
  { value: "year", label: "Year" },
  { value: "overall", label: "Overall" },
] as const;

export function ProgressScreen() {
  const { data, error, retry } = useApi<ProgressData>("/api/progress");
  const params = useSearchParams();
  const tab = params.get("tab") === "gaps" ? "gaps" : "performance";
  const router = useRouter();
  const raw = params.get("period");
  const period = raw === "month" || raw === "year" || raw === "overall" ? raw : "semester";
  useEffect(() => {
    const view = tab === "gaps" ? "Skill gaps" : ({ month: "This month", year: "This year", overall: "Overall" } as Record<string, string>)[period] ?? "This semester";
    document.title = `${view} · Progress · ${APP_NAME}`;
  }, [tab, period]);
  const setPeriod = (v: string) => router.replace(v === "semester" ? ROUTES.progress : `${ROUTES.progress}?period=${v}`, { scroll: false });
  const [showChanges, setShowChanges] = useState(false);
  const [busy, setBusy] = useState(false);
  const [mountedAt] = useState(() => Date.now());
  // a REVERT plan is an undo: its button re-applies the version it undid (Redo)
  const undone = data?.update.trigger === "REVERT";
  const [dismissedFor, setDismissedFor] = useState<number | null>(() => {
    try { return Number(localStorage.getItem("progress:dismissed-plan")) || null; } catch { return null; }
  });
  const dismissed = !!data?.update.version && dismissedFor === data.update.version;

  /** PROG-012: undo goes back to the previous plan version (redo re-applies the one undone); the recommender checks
   *  the plan still fits the student's record before it becomes current. */
  async function toggleUndo() {
    const to = data?.update.previousVersion;
    if (!to || busy) return;
    setBusy(true);
    try {
      await api("/api/progress/undo", { method: "POST", body: JSON.stringify({ toVersion: to }) });
      toast.success(undone ? "Plan change re-applied." : "Plan change undone. Your previous plan is back.");
      setShowChanges(false);
      retry();
      window.dispatchEvent(new CustomEvent("buddy:changed"));
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The plan couldn’t be changed back.");
    }
    setBusy(false);
  }

  function dismiss() {
    const v = data?.update.version ?? null;
    setDismissedFor(v);
    try { if (v) localStorage.setItem("progress:dismissed-plan", String(v)); } catch { /* private mode: dismissed for now */ }
  }

  const undoLabel = busy ? "Working…" : undone ? "Redo" : "Undo";
  const when = data?.update.at ? new Date(data.update.at) : null;
  const ago = when ? (() => { const d = Math.floor((mountedAt - when.getTime()) / 86_400_000); return d <= 0 ? "today" : d === 1 ? "yesterday" : `${d} days ago`; })() : "";

  return (
    <div className="rise grid grid-cols-[minmax(0,1fr)] gap-3">
      <Banner label="Progress" className="z-20 overflow-visible! pt-7! pb-2!">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="mr-3 text-[32px] leading-[1.1] font-extrabold tracking-[-0.02em] text-ink">
          {tab === "gaps" ? "Where the gaps are" : "Progress"}
        </h1>
        {tab === "gaps" ? (
          <Link href={ROUTES.progress} className={buttonClass({ variant: "secondary", size: "sm", className: "ml-auto" })}>Back to overview</Link>
        ) : (
          <Segmented label="Period" options={PERIODS} value={period} onChange={setPeriod} />
        )}
      </header>
      </Banner>

      {tab === "performance" && period !== "semester" ? (
        <PeriodView key={period} period={period as PeriodKind} />
      ) : !data ? (
        error ? <ErrorState message={error} onRetry={retry} /> : <LoadingState label="Loading progress" />
      ) : (
        <div className="rise animate-none! grid grid-cols-[minmax(0,1fr)] gap-4">
          {tab === "performance" ? (
            <>
              {!dismissed && (
                <section aria-label={`${ASSISTANT_NAME} plan update`} className="flex flex-wrap items-center gap-3 rounded-2xl border border-line bg-surface px-4 py-3">
                  <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-full bg-fill"><BuddyMark className="size-4" /></span>
                  <div className="min-w-[220px] flex-1">
                    <h2 className="text-[12px] font-bold tracking-wider text-muted uppercase">
                      {undone ? "You undid a plan change" : `${ASSISTANT_NAME} updated your plan`}{ago && ` · ${ago}`}
                    </h2>
                    <p className="text-sm font-semibold text-ink">
                      {data.update.summary}
                    </p>
                  </div>
                  {data.update.previousVersion && <Button variant="ghost" size="sm" disabled={busy} onClick={() => void toggleUndo()}>{undoLabel}</Button>}
                  <Button variant="secondary" size="sm" onClick={() => setShowChanges(true)}>See changes</Button>
                  <button type="button" aria-label="Dismiss plan update" onClick={dismiss}
                    className="grid size-8 place-items-center rounded-full hover:bg-hover">
                    <X aria-hidden className="size-4" />
                  </button>
                </section>
              )}
              <PerformanceTab data={data} />
            </>
          ) : (
            <GapsTab data={data} />
          )}
        </div>
      )}

      {/* "contents": the page's rise-in does not delay the drawer. */}
      {data && showChanges && (
        <div className="contents">
        <Drawer variant="panel" title="Plan changes" subtitle={`Plan v${data.update.version}${ago ? `, ${ago}` : ""}`} onClose={() => setShowChanges(false)}
          footer={data.update.previousVersion ? <Button variant="accent" size="sm" disabled={busy} onClick={() => void toggleUndo()}>{undoLabel}</Button> : undefined}>
          {data.update.changes.length === 0 && (
            <p className="rounded-xl border border-line p-4 text-sm text-muted">No course moved in this version; only your preferences or study blocks changed. Your semester plan is the same as before.</p>
          )}
          <ul className="grid gap-3">
            {data.update.changes.map((c) => (
              <li key={c.title} className="rounded-xl border border-line p-4">
                <h3 className="font-bold text-ink">{c.title}</h3>
                <p className="text-sm">
                  <s className="text-muted">{c.before}</s> moved to <b>{c.after}</b>
                </p>
                <p className="mt-1 text-[13px] text-muted">{c.why}</p>
              </li>
            ))}
          </ul>
        </Drawer>
        </div>
      )}
    </div>
  );
}
