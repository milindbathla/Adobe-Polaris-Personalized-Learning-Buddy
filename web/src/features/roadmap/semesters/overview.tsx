"use client";

import { ChevronLeft, ChevronRight, Info } from "lucide-react";
import { useCallback } from "react";
import { cn } from "@/lib/cn";
import type { PlanCard, PlanSemester, SemesterPlan } from "../types";
import { MissingSemesters } from "./missing-semesters";
import { RowOverlay } from "./row-overlay";
import { DARK, LABEL, SUGGESTED } from "./shared";
import type { Selection } from "./semester-card";

/** A semester on the timeline: one the plan holds, or an earlier one with nothing on record. */
interface Stop { number: number; sem?: PlanSemester; when?: string }

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

function Ring({ percent }: { percent: number | null | undefined }) {
  const r = 11, c = 2 * Math.PI * r;
  return (
    <svg aria-hidden viewBox="0 0 28 28" className="size-7 flex-none -rotate-90">
      <circle cx="14" cy="14" r={r} fill="none" stroke="currentColor" strokeOpacity={0.3} strokeWidth="3" />
      <circle cx="14" cy="14" r={r} fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - (percent ?? 0) / 100)} />
    </svg>
  );
}

/** The goals as a timeline of semesters: the picked one in full, its neighbours beside it. "Full goals" is the list view. */
export function GoalsOverview({ data, showPast, pick, onPick, selected, onSelect, details, onMissingSaved, onFull }: {
  data: SemesterPlan;
  showPast: boolean;
  /** Semester number on show; the current one when unset. */
  pick?: number;
  onPick: (n: number) => void;
  selected: Selection | null;
  onSelect: (s: Selection | null) => void;
  details: (s: Selection) => React.ReactNode;
  onMissingSaved: () => void;
  onFull: () => void;
}) {
  const stops: Stop[] = [
    ...(showPast ? data.missing.map((number, i) => ({ number, when: data.missingWhen[i] })) : []),
    ...data.semesters.filter((s) => showPast || s.state !== "completed").map((sem) => ({ number: sem.number, sem })),
  ].sort((a, b) => a.number - b.number);
  const at = Math.max(0, stops.findIndex((x) => x.number === (pick ?? data.semesters.find((s) => s.here)?.number)));
  const stop = stops[at];
  const unpin = useCallback(() => onSelect(null), [onSelect]);
  const go = (i: number) => { onSelect(null); onPick(stops[i].number); };
  const s = stop?.sem;

  const course = (c: PlanCard) => {
    const sel: Selection = { kind: "course", semester: s!.number, id: c.id };
    return (
      <RowOverlay key={c.id} pinned={selected?.id === c.id} onUnpin={unpin} label={c.title} details={() => details(sel)}>
        <button type="button" aria-label={`Open ${c.title}`} aria-expanded={selected?.id === c.id} onClick={() => onSelect(selected?.id === c.id ? null : sel)}
          className="flex min-h-14 w-full items-center gap-2 rounded-xl border border-line bg-surface px-3.5 py-2 text-left text-sm font-bold text-ink shadow-[0_1px_3px_rgba(0,0,0,0.04)] hover:border-text">
          <span className="mr-auto min-w-0">{c.title}</span><Info aria-hidden className="size-4 flex-none text-muted" />
        </button>
      </RowOverlay>
    );
  };
  const open = (o: PlanSemester["open"][number]) => {
    const sel: Selection = { kind: "open", semester: s!.number, id: o.id };
    return (
      <RowOverlay key={o.id} pinned={selected?.id === o.id} onUnpin={unpin} label={o.title} details={() => details(sel)}>
        <button type="button" aria-label={`Open ${o.title}`} aria-expanded={selected?.id === o.id} onClick={() => onSelect(selected?.id === o.id ? null : sel)}
          className="flex min-h-14 w-full items-center gap-2 rounded-xl border border-line bg-surface px-3.5 py-2 text-left text-sm font-bold text-ink hover:border-text">
          <span className="mr-auto min-w-0">{o.title}</span><Info aria-hidden className="size-4 flex-none text-muted" />
        </button>
      </RowOverlay>
    );
  };

  const core = s?.courses.filter((c) => !c.elective) ?? [];
  const electives = s?.courses.filter((c) => c.elective) ?? [];
  const electiveCount = electives.length + (s?.open.length ?? 0);
  // this semester: the goal's skills; a later one: the skills its courses are chosen to build
  const skills = s?.state === "now" ? [...data.goalSkills] : s?.state === "suggested" ? [...new Set(s.courses.flatMap((c) => (c.builds ? [c.builds] : [])))] : [];
  const side = (i: number) => {
    const x = stops[i];
    if (!x) return <div />;
    const planned = x.sem?.state === "suggested";
    return (
      <button type="button" onClick={() => go(i)} style={planned ? SUGGESTED : undefined}
        className={cn("flex min-w-0 flex-col items-start gap-1.5 self-start rounded-2xl p-3.5 text-left text-xs text-muted", !planned && "bg-fill")}>
        <b className="text-[13px] text-ink">Semester {x.number}</b>
        {!x.sem && <span className="rounded-full border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-bold">Nothing on record</span>}
        {planned && <span className="rounded-full bg-purple-soft px-2 py-0.5 text-[11px] font-bold text-purple-ink">Suggested</span>}
        {x.sem?.state === "completed" && <span className="font-bold">Completed</span>}
        {x.sem && <>{x.sem.range && <span>{x.sem.range}</span>}<span>{count(x.sem.courses.length + x.sem.open.length, "course")}</span></>}
      </button>
    );
  };

  return (
    <div className="flex flex-col gap-4 rounded-2xl border border-line bg-surface p-5">
      <ul className="flex flex-wrap justify-end gap-x-4 gap-y-1 text-xs font-bold text-sub">
        <li className="flex items-center gap-1.5"><i className="size-3 rounded-full border-[1.5px] border-ink" />Completed</li>
        <li className="flex items-center gap-1.5"><i className="size-3 rounded-full bg-accent" />Selected</li>
        <li className="flex items-center gap-1.5"><i className="size-3 rounded-full border border-line-strong" />Upcoming</li>
        <li className="flex items-center gap-1.5"><i className="size-3 rounded-[3px] border border-purple" />AI suggested</li>
      </ul>

      <div className="relative flex items-center justify-around py-4">
        <span aria-hidden className="absolute inset-x-0 top-1/2 h-1 -translate-y-1/2 rounded-full bg-hover" />
        {[at - 1, at, at + 1].map((i) => {
          const x = stops[i];
          // not `key={i}`: an index can equal a semester number (the empty slot after Sem 8 is index 8), and two
          // children keyed 8 left stale pills behind when stepping back (3 pills became 4 or 5)
          if (!x) return <span key={`empty-${i}`} className="w-24" />;
          const on = i === at, st = x.sem?.state;
          return (
            <button key={x.number} type="button" aria-current={on || undefined} onClick={() => go(i)}
              className={cn("relative flex h-11 items-center gap-2 rounded-full border px-5 text-base font-bold", on ? "border-accent bg-accent text-white shadow-[0_6px_16px_rgba(59,99,251,0.35)]"
                : !x.sem || st === "completed" ? "border-dashed border-ink bg-surface text-ink" : "border-line-strong bg-surface text-ink")}>
              {st === "now" && <><Ring percent={x.sem!.studyDone} /></>}Sem {x.number}
            </button>
          );
        })}
      </div>

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,2.6fr)_minmax(0,1fr)]">
        {side(at - 1)}
        {!s ? (
          <section aria-label={`Semester ${stop?.number}`} className="flex flex-col gap-3 rounded-2xl border border-line p-5 shadow-[0_6px_18px_rgba(0,0,0,0.05)]">
            <h2 className="text-lg font-bold text-ink">Semester {stop?.number}</h2>
            <span className="w-fit rounded-full border border-line-strong px-2 py-0.5 text-xs font-bold text-sub">Nothing on record</span>
            <MissingSemesters numbers={data.missing} months={data.missingWhen} onSaved={onMissingSaved} />
          </section>
        ) : (
          <section id={`semester-${s.number}`} aria-label={`Semester ${s.number}`} className="flex min-w-0 flex-col gap-4 rounded-2xl border border-line p-5 shadow-[0_6px_18px_rgba(0,0,0,0.05)]">
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="text-xl font-bold text-ink">{s.range ?? s.when}</h2>
              {s.here && <span className="rounded-full border-2 border-ink px-2.5 text-xs font-bold text-ink">You are here</span>}
              {s.week && <span className="text-xs text-muted">{s.week}</span>}
              <span className="ml-auto text-sm text-muted">
                {s.state === "now" ? <><b className="text-3xl text-ink">{s.studyDone ?? "–"}</b>{s.studyDone != null && "% complete"}{s.studyDone == null && " nothing due yet"}</>
                  : s.state === "completed" ? "Completed" : "Suggested"}
              </span>
            </div>
            {s.state === "now" && <div role="progressbar" aria-label="Study done" aria-valuenow={s.studyDone ?? 0} aria-valuemin={0} aria-valuemax={100} className="h-2 overflow-hidden rounded-full bg-hover"><div className="h-full rounded-full bg-accent" style={{ width: `${s.studyDone ?? 0}%` }} /></div>}
            <div className="grid gap-5 md:grid-cols-[minmax(0,1fr)_200px]">
              <div className="flex flex-col gap-3">
                <h3 className={LABEL}>Compulsory courses · {core.length}</h3>
                {core.length ? <div className="grid gap-2 sm:grid-cols-2">{core.map(course)}</div> : <p className="text-[13px] text-muted">No compulsory courses planned</p>}
                <h3 className={cn(LABEL, "mt-2")}>Electives · {electiveCount}</h3>
                {electiveCount ? <div className="grid gap-2 sm:grid-cols-2">{electives.map(course)}{s.open.map(open)}</div> : <p className="text-[13px] text-muted">No electives planned</p>}
              </div>
              <div className="flex flex-col gap-2">
                <h3 className={LABEL}>Goal skills</h3>
                {skills.length ? skills.map((k) => <span key={k} className="rounded-xl border-[1.5px] border-purple bg-surface px-3 py-2 text-[13px] font-semibold text-ink">{k}</span>)
                  : <p className="text-[13px] text-muted">{s.state === "completed" ? "No skills on record for this semester" : "No goal skills yet"}</p>}
              </div>
            </div>
          </section>
        )}
        {side(at + 1)}
      </div>

      <div className="relative flex items-center justify-center gap-3 pt-2">
        <button type="button" aria-label="Previous semester" disabled={at === 0} onClick={() => go(at - 1)} className="grid size-9 place-items-center rounded-full border border-line-strong bg-surface disabled:opacity-40"><ChevronLeft aria-hidden className="size-4" /></button>
        <div className="flex items-center gap-2">
          {stops.map((x, i) => <button key={x.number} type="button" aria-label={`Semester ${x.number}`} onClick={() => go(i)} className={cn("size-2.5 rounded-full border border-ink", i === at ? "bg-ink" : "bg-surface")} />)}
        </div>
        <button type="button" aria-label="Next semester" disabled={at === stops.length - 1} onClick={() => go(at + 1)} className="grid size-9 place-items-center rounded-full border border-line-strong bg-surface disabled:opacity-40"><ChevronRight aria-hidden className="size-4" /></button>
        <button type="button" onClick={onFull} className={cn(DARK, "ml-auto bg-accent shadow-none sm:absolute sm:right-0")}>Full Goals →</button>
      </div>
    </div>
  );
}
