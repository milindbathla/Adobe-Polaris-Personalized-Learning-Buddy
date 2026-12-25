"use client";

import { ChevronRight } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { buttonClass } from "@/components/ui/button";
import { useState } from "react";
import { CountUp } from "@/components/ui/count-up";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import { StartWhereYouLeftOff, useDashboardEmpty } from "./empty";
import { Loaded } from "./loaded";
import { ResumeDialog } from "./resume-dialog";
import { ICONS, TONE } from "./resume-looks";
import type { ResumeItem } from "./types";

/** Illustrations from the design; a chat has none and keeps its icon tile. */
const ART = {
  course: { src: "/images/dash/course.png", width: 105 },
  quiz: { src: "/images/dash/quiz.png", width: 97 },
  skill: { src: "/images/dash/skill.png", width: 121 },
} as const;

const CARD = "group relative flex min-w-0 flex-col gap-2.5 overflow-hidden rounded-2xl border border-hover bg-surface px-[18px] py-4 transition hover:-translate-y-0.5 hover:shadow-[0_6px_18px_rgba(0,0,0,0.07)]";

function ResumeCard({ item, index }: { item: ResumeItem; index: number }) {
  const Icon = ICONS[item.kind];
  const tone = TONE[item.kind];
  // The headline figure is the progress, or the first part of the note ("20 min, planned by Buddy").
  const [figure = "", ...rest] = item.progressLabel ? [item.progressLabel] : (item.meta ?? "").split(", ");
  const [number, ...unit] = figure.split(" ");
  const body = (
    <>
      <span className="flex min-h-[84px] items-start justify-between gap-2">
        <span className="flex items-baseline">
          <b className="text-[32px] leading-none font-bold tracking-[-0.01em] text-ink tabular-nums">
            {/^\d+%$/.test(number) ? (
              <>
                <span aria-hidden><CountUp value={parseInt(number, 10)} suffix="%" /></span>
                <span className="sr-only">{number}</span>
              </>
            ) : number}
          </b>
          <span className="ml-[5px] text-sm text-muted">{unit.join(" ")}</span>
        </span>
        {item.kind in ART ? (
          <span aria-hidden className="pointer-events-none absolute top-1.5 right-2 flex">
            <Image src={ART[item.kind as keyof typeof ART].src} alt="" width={ART[item.kind as keyof typeof ART].width} height={128}
              className="block h-[128px] flex-none object-contain" style={{ width: ART[item.kind as keyof typeof ART].width }} />
          </span>
        ) : (
          <span className={cn("grid size-10 shrink-0 place-items-center rounded-xl", tone.soft, tone.ink)}>
            <Icon aria-hidden className="size-[18px]" />
          </span>
        )}
      </span>
      <span className="flex min-w-0 flex-col gap-0.5">
        <span className="truncate text-xs text-muted">{item.context}</span>
        <b className="truncate text-sm leading-tight" title={item.title}>{item.title}</b>
      </span>
      {item.progress === undefined ? (
        <span className="mt-auto truncate text-xs text-sub first-letter:uppercase">{rest.join(", ")}</span>
      ) : (
        <span role="progressbar" aria-label={`${item.title} progress`} aria-valuenow={item.progress} aria-valuemin={0} aria-valuemax={100}
          className="mt-auto flex h-1 overflow-hidden rounded-[2px]"
          style={{ backgroundImage: `repeating-linear-gradient(90deg, ${tone.hex}40 0 2px, transparent 2px 5px)` }}>
          <span className={cn("grow-x h-full rounded-[2px]", tone.bg)} style={{ width: `${item.progress}%`, "--d": `${index * 120}ms` } as React.CSSProperties} />
        </span>
      )}
      <span className="flex items-center justify-between border-t border-fill pt-2.5 text-[13px] font-bold group-hover:text-accent">
        <span className="link-draw">{item.action}</span>
        <ChevronRight aria-hidden className="nudge-x size-4" />
      </span>
    </>
  );
  return item.href ? (
    <Link href={item.href} className={cn(CARD, "hover:border-disabled")}>{body}</Link>
  ) : (
    <div aria-disabled title="Coming soon" className={cn(CARD, "opacity-60 hover:translate-y-0 hover:shadow-none")}>{body}</div>
  );
}

export function ResumeCards({ className }: { className?: string }) {
  const state = useApi<ResumeItem[]>("/api/dashboard/resume");
  const [all, setAll] = useState(false);
  const { fresh } = useDashboardEmpty();
  if (fresh) return <StartWhereYouLeftOff className={className} />;
  // Finished work (a quiz scored through, 100% progress) is not "left off".
  const left = state.data?.filter((i) => i.progress === undefined || i.progress < 100);
  return (
    <section aria-labelledby="resume-heading" className={cn("flex flex-col gap-2.5", className)}>
      <div className="flex items-center gap-2">
        <h2 id="resume-heading" className="text-xl font-extrabold">Pick up where you left off</h2>
        {left && <span className="rounded-full bg-hover px-2 py-px text-xs font-bold text-sub tabular-nums">{left.length}</span>}
        <button type="button" onClick={() => setAll(true)} className="ml-auto text-[15px] font-bold text-accent hover:underline">View all</button>
        {all && <ResumeDialog items={left ?? []} onClose={() => setAll(false)} />}
      </div>
      <Loaded state={state} label="Loading recent work">
        {() => {
          // three at most here; "View all" has the rest
          const items = left!.slice(0, 3);
          return items.length ? (
            <ul className="rise grid flex-1 grid-cols-[repeat(auto-fill,minmax(200px,1fr))] gap-3">
              {items.map((item, i) => <li key={item.id} className="grid min-w-0"><ResumeCard item={item} index={i} /></li>)}
            </ul>
          ) : (
            <div className="rounded-2xl border border-dashed border-disabled p-8 text-center">
              <p className="font-bold text-ink">You are all caught up</p>
              <p className="mt-1 text-sm text-muted">Nothing is waiting for you right now.</p>
              <Link href={`${ROUTES.workbook}?tab=quizzes`} className={buttonClass({ variant: "ghost", size: "sm", className: "mt-3" })}>See results</Link>
            </div>
          );
        }}
      </Loaded>
    </section>
  );
}
