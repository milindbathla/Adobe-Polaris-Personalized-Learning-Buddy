"use client";

import { ArrowUpRight, ChevronLeft, ChevronRight, Plus } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Card } from "@/components/ui/card";
import { Segmented } from "@/components/ui/segmented";
import { EmptyState } from "@/components/ui/states";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import { DEMO_NOW, ROUTES } from "@/lib/constants";
import { useMissingClasses } from "@/features/timeline/class-schedule";
import { dayView } from "./day-view";
import { Gantt, GanttLegend } from "./gantt";
import { Loaded } from "./loaded";
import type { Schedule } from "./types";
import type { User } from "@/types/core";

const VIEWS = [
  { value: "day", label: "Day" },
  { value: "week", label: "Week" },
] as const;

/** Days that one press of the arrows moves. */
const STEP = { day: 1, week: 7 };
const ADD = `${ROUTES.timeline}?add=1`;

export function ScheduleCard({ className }: { className?: string }) {
  const [viewName, setViewName] = useState<(typeof VIEWS)[number]["value"]>("day");
  // Shift from today in days, weeks or four-week blocks, by view.
  const [offset, setOffset] = useState(0);
  const { data: user } = useApi<User>("/api/me");
  const study = useApi<{ studied: { hours: number; streak: number } | null }>("/api/study?period=week&studied=1");
  const date = new Date(DEMO_NOW.getTime() + offset * STEP[viewName] * 86_400_000);
  const state = useApi<Schedule>(`/api/dashboard/schedule${offset ? `?at=${encodeURIComponent(date.toISOString())}` : ""}`);
  // The Week tab is the calendar week, Monday to Sunday.
  const view = state.data && (viewName === "day" ? dayView(state.data.week, date, offset ? null : DEMO_NOW)
    : (state.data.calendarWeek ?? state.data.week));
  const missing = useMissingClasses();
  // The last day's rows stay on screen while the next day loads; dim them until they match the date.
  const stale = viewName === "day" && !!state.data && state.data.week.columns[0].bottom !== String(date.getDate());
  // nothing at all this week: invite the student to add things, rather than only calling the day free
  const bare = !!state.data && [state.data.week, state.data.calendarWeek ?? state.data.week]
    .every((v) => !v.groups.some((g) => g.rows.length) && !v.classes.some(Boolean));
  const empty = view && !view.groups.some((g) => g.rows.length)
    && !(viewName === "day" ? state.data?.week.classes[0] : view.classes.some(Boolean));

  // the weekly plan is for goals (D129): with none, say why there is no study time rather than leave it unsaid
  const noGoal = user?.goal.title === "No goal set" && !!view && !view.groups.some((g) => g.key === "studyPlan" && g.rows.length);

  return (
    <Card aria-labelledby="schedule-heading" className={cn("rise flex flex-col gap-4 border-hover!", className)}>
      <div className="flex flex-wrap items-center gap-3">
        <div className="mr-auto">
          <h2 id="schedule-heading" className="text-xl font-extrabold">Your schedule</h2>
          <p aria-live="polite" className="sr-only">{view?.summary}</p>
        </div>
        {view && (
          <div className="flex h-[34px] items-center gap-1 rounded-full border border-line-strong px-1.5 text-[13px] font-bold">
            <button type="button" aria-label={`Previous ${viewName}`} onClick={() => setOffset(offset - 1)}
              className="grid size-6 place-items-center rounded-full hover:bg-hover">
              <ChevronLeft aria-hidden className="size-3.5" />
            </button>
            {view.range}
            <button type="button" aria-label={`Next ${viewName}`} onClick={() => setOffset(offset + 1)}
              className="grid size-6 place-items-center rounded-full hover:bg-hover">
              <ChevronRight aria-hidden className="size-3.5" />
            </button>
          </div>
        )}
        <Segmented label="Schedule range" options={VIEWS} value={viewName} onChange={(v) => { setViewName(v); setOffset(0); }} />
        {/* adding happens on the Timeline tab; it glows while a course has no class time (D108) */}
        <Link href={ADD} className={cn("flex h-9 items-center gap-1.5 rounded-full bg-accent px-3.5 text-[13px] font-bold text-white hover:brightness-95", missing > 0 && "class-glow")}>
          <Plus aria-hidden className="size-4" />Add
          {missing > 0 && <span className="sr-only">: {missing} courses have no class times</span>}
        </Link>
        <Link href={ROUTES.timeline} aria-label="Open timeline"
          className="grid size-9 place-items-center rounded-full border border-line-strong text-sub hover:bg-fill">
          <ArrowUpRight aria-hidden className="size-4" />
        </Link>
      </div>
      {study.data?.studied && (
        <Link href={ROUTES.progress} className="-mt-2.5 self-start text-[13px] text-muted hover:underline">
          Studied this week: {study.data.studied.hours} h · streak {study.data.studied.streak} d
        </Link>
      )}
      {noGoal && (
        <p className="-mt-2.5 text-[13px] text-muted">
          No main goal is set, so Polaris plans study time only around exams and your own deadlines.{" "}
          <Link href={ROUTES.roadmap} className="font-bold text-text underline">Set a goal</Link>
        </p>
      )}
      <Loaded state={state} label="Loading schedule">
        {() =>
          view && !empty ? (
            <div aria-busy={stale} className={cn("flex flex-1 flex-col gap-4", stale && "opacity-50")}>
              <Gantt view={view} day={viewName === "day"} showNow={viewName === "day" ? !offset : view.columns.some((c) => c.current)} />
              <GanttLegend />
            </div>
          ) : bare ? (
            <div className="flex flex-col items-center gap-3 rounded-xl border border-[#EDEDED] px-6 py-8 text-center">
              <b className="text-base text-ink">Nothing on your schedule yet</b>
              <p className="max-w-[380px] text-[13px] text-muted">Add your classes, deadlines and exams, and Polaris plans study time around them.</p>
              <div className="flex gap-2">
                <Link href={`${ROUTES.timeline}?tab=classes`} className="flex h-9 items-center rounded-full bg-accent px-3.5 text-[13px] font-bold text-white hover:brightness-95">Add class</Link>
                <Link href={ADD} className="flex h-9 items-center rounded-full border border-line-strong px-3.5 text-[13px] font-bold text-text hover:bg-fill">Add more</Link>
              </div>
            </div>
          ) : (
            <EmptyState title="Nothing scheduled" hint="Classes, deadlines and study blocks will show here." />
          )
        }
      </Loaded>
    </Card>
  );
}
