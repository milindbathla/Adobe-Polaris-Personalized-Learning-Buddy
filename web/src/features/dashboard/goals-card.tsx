"use client";

import { CalendarClock, ChevronUp, Plus, Target, Trash2, Undo2 } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useEffect, useState } from "react";
import { InlineAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import { Loaded } from "./loaded";

interface ShortGoal { id: string; kind: "exam" | "own" | "skill"; title: string; dueAt: string | null; progress: number | null; note: string; href?: string }

const OPEN_KEY = "compass:dash-goals-open";
/** Goals shown when the card is minimised: enough to keep the column level with the schedule beside it. */
const SHOWN = 3;
let remembered = true; // used when the browser blocks storage: the choice then lasts until the page is reloaded

function readOpen() {
  try {
    const saved = localStorage.getItem(OPEN_KEY);
    if (saved !== null) return saved !== "0";
  } catch {
    // blocked storage
  }
  return remembered;
}

/** Content that glides shut (and is skipped by keyboard and screen readers while shut). */
function Fold({ open, id, children }: { open: boolean; id: string; children: React.ReactNode }) {
  return (
    <div id={id} inert={!open} className={cn("grid transition-[grid-template-rows] duration-300 ease-[var(--ease)]", open ? "grid-rows-[1fr]" : "grid-rows-[0fr]")}>
      <div className="min-h-0 overflow-hidden">{children}</div>
    </div>
  );
}

/** Short-term goals: upcoming mid-sems, end-sems, exams and tests (with readiness, from the calendar and mastery),
 *  the plan's skill goals (with progress), and the student's own near-term goals, ticked off or removed here. The career goal is the Main goal card. */
export function GoalsCard() {
  const state = useApi<ShortGoal[]>("/api/short-goals");
  const [done, setDone] = useState<string | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  // The list can be long and pushes the page down, so the card can show just the first few goals; the choice is
  // remembered in this browser. It starts open (what the server renders) and applies the saved choice just after the
  // page has loaded, so there is no mismatch between server and browser.
  const [open, setOpen] = useState(true);
  useEffect(() => {
    const id = setTimeout(() => setOpen(readOpen()), 0);
    return () => clearTimeout(id);
  }, []);
  function toggle() {
    const next = !open;
    remembered = next;
    setOpen(next);
    try {
      localStorage.setItem(OPEN_KEY, next ? "1" : "0");
    } catch {
      // not remembered across reloads
    }
  }

  async function setStatus(g: ShortGoal, status: "done" | "open" | "dropped") {
    try {
      await api(`/api/short-goals/${encodeURIComponent(g.id)}`, { method: "PATCH", body: JSON.stringify({ status }) });
      setDone(status === "done" ? g.id : null);
      state.retry();
      if (status === "done") toast.success(`Done: ${g.title}`);
    } catch (err) {
      toast.error(err instanceof ApiError && err.detail ? err.detail : "That didn’t save.");
    }
  }

  // The note already says "35% ready", so the bar is left out when the card is minimised to keep each goal short.
  const renderGoal = (g: ShortGoal, bar = true) => (
    <li key={g.id} className="flex flex-col gap-2 border-b border-fill py-3">
      <span className="flex items-start gap-2">
        {g.kind === "exam" ? <CalendarClock aria-hidden className="mt-0.5 size-4 shrink-0 text-sub" />
          : g.kind === "skill" ? <Target aria-hidden className="mt-0.5 size-4 shrink-0 text-sub" />
          : <button type="button" aria-label={`Mark “${g.title}” done`} onClick={() => void setStatus(g, "done")}
              className="mt-0.5 grid size-4 shrink-0 place-items-center rounded border border-line-strong hover:border-ink" />}
        {g.href ? <Link href={g.href} className="text-sm font-bold wrap-anywhere hover:underline">{g.title}</Link>
          : <b className="text-sm wrap-anywhere">{g.title}</b>}
        {g.kind === "own" && (
          <button type="button" aria-label={`Remove “${g.title}”`} onClick={() => setRemoving(g.id)}
            className="ml-auto grid size-6 shrink-0 place-items-center rounded-full text-muted hover:bg-hover hover:text-ink">
            <Trash2 aria-hidden className="size-3.5" />
          </button>
        )}
      </span>
      {removing === g.id && (
        <span role="alertdialog" aria-label="Remove this goal?" className="flex flex-wrap items-center gap-2">
          <span className="flex-1 text-xs font-semibold text-ink">Remove this goal?</span>
          <Button variant="secondary" size="sm" onClick={() => setRemoving(null)}>Cancel</Button>
          <Button variant="accent" size="sm" onClick={() => { setRemoving(null); void setStatus(g, "dropped"); }}>Remove</Button>
        </span>
      )}
      {bar && g.progress !== null && (
        <span role="progressbar" aria-label={`${g.title} progress`} aria-valuenow={g.progress} aria-valuemin={0} aria-valuemax={100}
          className="flex h-2 overflow-hidden rounded bg-[repeating-linear-gradient(90deg,#dcefec_0_2px,#fff_2px_5px)]">
          <span className="rounded bg-teal" style={{ width: `${g.progress}%` }} />
        </span>
      )}
      <span className={cn("text-xs text-muted", g.note === "Overdue" && "font-semibold text-[#b42318]")}>{g.note}</span>
    </li>
  );

  const doneGoal = done ? { id: done } : null;
  return (
    <Card aria-labelledby="goals-heading" className="flex min-w-0 flex-col border-hover!">
      <div className="flex items-center gap-2">
        <h2 id="goals-heading" className="text-xl font-extrabold">Short-term goals</h2>
        {state.data && <span className="rounded-full bg-fill px-2 py-px text-xs font-bold text-sub tabular-nums">{state.data.length}</span>}
        <Link href={ROUTES.addGoal} className="ml-auto flex h-8 shrink-0 items-center gap-1.5 rounded-full bg-fill px-3 text-[13px] font-bold text-ink hover:bg-hover">
          <Plus aria-hidden className="size-4" />Add goal
        </Link>
      </div>
      <div className="flex flex-col gap-3 pt-3">
      <Loaded state={state} label="Loading goals">
        {(goals) =>
          goals.length ? (
            <>
              <ul aria-live="polite">{goals.slice(0, SHOWN).map((g) => renderGoal(g, open || goals.length <= SHOWN))}</ul>
              {goals.length > SHOWN && (
                <>
                  <Fold open={open} id="goals-more"><ul>{goals.slice(SHOWN).map((g) => renderGoal(g))}</ul></Fold>
                  <button type="button" onClick={toggle} aria-expanded={open} aria-controls="goals-more"
                    className="flex items-center gap-1 self-start rounded-full border border-line-strong px-3 py-1 text-xs font-bold text-sub hover:bg-fill">
                    {open ? "Show fewer" : `Show all ${goals.length}`}
                    <ChevronUp aria-hidden className={cn("size-3.5 transition-transform duration-300", !open && "rotate-180")} />
                  </button>
                </>
              )}
            </>
          ) : (
            <div className="flex flex-col items-center gap-2.5 py-4 text-center">
              <Image src="/images/dash/empty-goals.png" alt="" aria-hidden width={112} height={120} className="h-[120px] w-[112px] object-contain" />
              <span className="text-[13px] text-muted">No short-term goals yet. Tests on your calendar show here.</span>
            </div>
          )
        }
      </Loaded>
      {doneGoal && (
        <InlineAlert tone="success" onDismiss={() => setDone(null)}
          action={<button type="button" className="flex items-center gap-1 text-xs font-bold underline" onClick={() => void setStatus({ id: doneGoal.id } as ShortGoal, "open")}><Undo2 className="size-3.5" />Undo</button>}>
          Marked done.
        </InlineAlert>
      )}
      </div>
    </Card>
  );
}
