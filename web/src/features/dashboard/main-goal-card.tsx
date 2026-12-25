"use client";

import { ArrowUpRight } from "lucide-react";
import Link from "next/link";
import { useApi } from "@/hooks/use-api";
import { useCountUp } from "@/hooks/use-count-up";
import { TickRing } from "@/components/ui/progress";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import type { User } from "@/types/core";
import { WelcomeCard, useDashboardEmpty } from "./empty";
import { Loaded } from "./loaded";

const BARS = 48;
// The ticks up to the percentage are blue, the next two fade, the rest are grey.

function barColour(i: number, percent: number) {
  const exact = (percent / 100) * BARS;
  const full = Math.floor(exact);
  if (i < full) return "#3B63FB";
  if (exact === full) return "var(--gauge-rest, #EEF2F1)";
  return i === full ? "#9DB1FD" : i === full + 1 ? "#D3DDFE" : "var(--gauge-rest, #EEF2F1)";
}

/** The gauge: the ticks light up one after another as the number counts up; the label always holds the true value. */
function GoalGauge({ percent }: { percent: number }) {
  const { value, ref } = useCountUp<HTMLSpanElement>(percent);
  return (
    <span ref={ref} role="img" aria-label={`${percent}% of the way`} className="block w-full">
      <TickRing ticks={BARS} className="w-[136px]" tick={(i) => ({
        className: i < Math.floor((value / 100) * BARS) ? "gauge-live" : undefined,
        style: { stroke: barColour(i, value), "--i": i / 3 } as React.CSSProperties,
      })}>
        <b className="block text-[26px] leading-none font-extrabold tracking-[-0.02em] text-ink">{value === percent ? percent : Math.round(value)}%</b>
        <span className="mt-1 block text-[11px] text-muted">of the way</span>
      </TickRing>
    </span>
  );
}

export function MainGoalCard({ className }: { className?: string }) {
  const state = useApi<User>("/api/me");
  const { welcome, known } = useDashboardEmpty();
  // the welcome card needs neither the length of the programme nor a gauge
  const programme = useApi<{ semesters: number | null }>(known && !welcome ? "/api/dashboard/programme" : null);
  if (welcome) return <WelcomeCard className={className} />;
  return (
    <section aria-labelledby="main-goal-heading" className={cn("rise group flex min-w-0 flex-col gap-2.5 rounded-2xl border border-hover bg-surface px-[18px] py-4 transition hover:-translate-y-0.5 hover:border-disabled hover:shadow-[0_6px_18px_rgba(0,0,0,0.07)]", className)}>
      <div className="flex items-center gap-2">
        <h2 id="main-goal-heading" className="mr-auto text-xl font-extrabold">Main goal</h2>
        <Link href={ROUTES.roadmap} aria-label="Open plan"
          className="grid size-9 place-items-center rounded-full border border-line-strong text-sub transition group-hover:border-accent group-hover:bg-[#e9eeff] group-hover:text-accent">
          <ArrowUpRight aria-hidden className="size-4" />
        </Link>
      </div>
      <Loaded state={state} label="Loading goal">
        {({ goal, semester }) =>
          goal.title ? (
            // the name beside the ring, not above it, keeps this card as short as the ones next to it
            <div className="flex flex-1 items-center gap-3">
              <div className="flex min-w-0 flex-1 flex-col gap-1">
                <b className="text-lg leading-[1.2] font-extrabold text-ink">{goal.title}</b>
                <span className="text-[13px] text-muted">Semester {semester}{programme.data?.semesters ? ` of ${programme.data.semesters}` : ""}</span>
              </div>
              <div className="w-[136px] shrink-0">
                <GoalGauge percent={goal.percent} />
              </div>
            </div>
          ) : (
            <p className="flex flex-1 items-center text-sm text-muted">No goal set yet.</p>
          )
        }
      </Loaded>
    </section>
  );
}
