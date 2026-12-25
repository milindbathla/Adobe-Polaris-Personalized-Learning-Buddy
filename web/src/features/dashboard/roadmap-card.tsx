"use client";

import { ArrowUpRight } from "lucide-react";
import Link from "next/link";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/states";
import { useTopicChecks } from "@/features/course/topic-checks";
import { useApi } from "@/hooks/use-api";
import { ROUTES } from "@/lib/constants";
import { CourseTable } from "./course-table";
import { useDashboardEmpty } from "./empty";
import { Loaded } from "./loaded";
import { SemesterSummary } from "./semester-summary";
import { SpiPrompt } from "./spi-prompt";
import type { Roadmap, Semester } from "./types";

export function RoadmapCard() {
  // A student with no goal has no plan to build: the planner would refuse, so the heavy read is not made at all.
  const { welcome, known } = useDashboardEmpty();
  const state = useApi<Roadmap>(known && !welcome ? "/api/dashboard/roadmap" : null);
  const checks = useTopicChecks();
  /** The student's own ticks and SPI laid over the plan: they decide the current semester's progress, nothing else. */
  const mine = (s: Semester): Semester => {
    const spi = checks.spi(s.n);
    if (s.status !== "current") return spi && s.status === "completed" && !s.spi ? { ...s, spi } : s;
    return {
      ...s,
      courses: s.courses.map((c) => (checks.started(c.code) ? { ...c, topicsDone: Math.min(c.topicsTotal, checks.done(c.code).length) } : c)),
      facts: spi ? [...s.facts, { label: "SPI", value: spi }] : s.facts,
    };
  };

  return (
    <Card aria-labelledby="roadmap-heading" className="rise flex min-w-0 flex-col gap-5 border-hover!">
      <div className="flex flex-wrap items-center gap-3">
        <div className="mr-auto flex min-w-0 basis-full flex-wrap sm:basis-auto items-baseline gap-x-2.5">
          <h2 id="roadmap-heading" className="text-xl font-extrabold">Plan</h2>
          {state.data && state.data.headline !== "No plan yet" && <span className="min-w-0 truncate text-[15px] text-muted">({state.data.headline.replace(/ · plan v\d+$/, "")})</span>}
        </div>
        {state.data && <span className="rounded-full bg-fill px-2.5 py-0.5 text-xs text-muted">{state.data.yearLabel}</span>}
        {state.data && (
          <Link href={`${ROUTES.roadmap}?edit=courses`} className="flex h-8 items-center rounded-full border border-line-strong px-3 text-xs font-bold whitespace-nowrap text-sub hover:bg-fill">
            Add or drop courses
          </Link>
        )}
        <Link href={ROUTES.roadmap} aria-label="Open goals"
          className="grid size-9 shrink-0 place-items-center rounded-full border border-line-strong text-sub hover:bg-fill">
          <ArrowUpRight aria-hidden className="size-4" />
        </Link>
      </div>
      {/* the planner refuses a plan without a goal; that is an expected state, not a failure */}
      {welcome || state.error?.includes("no goal yet") ? <EmptyState title="No plan yet" hint="Add a goal to get a plan." /> : <Loaded state={state} label="Loading plan">
        {(data) => {
          // The card shows the current semester only; every term is on the Goals tab.
          const current = data.semesters.find((s) => s.status === "current") ?? data.semesters.find((s) => s.status === "planned");
          if (!current) return <EmptyState title="No plan yet" hint="Set a goal to see your semester." />;
          const semester = mine(current);
          return (
            <>
              {semester.status === "current" && <SpiPrompt semester={semester} spi={checks.spi(semester.n)} onSave={(v) => checks.setSpi(semester.n, v)} />}
              <div className="grid grid-cols-1 gap-6 xl:grid-cols-[260px_minmax(0,1fr)]">
                <SemesterSummary semester={semester} />
                <div className="min-w-0 overflow-x-auto"><div className="min-w-[560px]"><CourseTable semester={semester} /></div></div>
              </div>
            </>
          );
        }}
      </Loaded>}
    </Card>
  );
}
