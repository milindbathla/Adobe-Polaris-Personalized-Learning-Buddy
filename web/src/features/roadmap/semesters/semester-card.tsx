"use client";

import { CircleDot, X } from "lucide-react";
import { useCallback } from "react";
import { cn } from "@/lib/cn";
import type { PlanCard, PlanSemester } from "../types";
import { RowOverlay } from "./row-overlay";
import { coursePercent, LABEL, meetingText, ROW, semesterPercent, SUGGESTED, TAG, type Skill } from "./shared";

export type Selection =
  | { kind: "course"; semester: number; id: string }
  | { kind: "open"; semester: number; id: string }
  | { kind: "skill"; id: string };

function Bar({ percent, planned }: { percent: number; planned?: boolean }) {
  return (
    <span aria-hidden className={cn("flex h-2 w-full overflow-hidden rounded-full", planned ? "border border-line-strong bg-surface bg-[radial-gradient(#9addd8_1px,transparent_1.2px)] bg-[length:5px_5px]" : "bg-teal-soft")}>
      <span className="rounded-full bg-teal" style={{ width: `${planned ? 0 : percent}%` }} />
    </span>
  );
}

function Facts({ title, rows }: { title: string; rows: [string, string | number][] }) {
  return (
    <div className="flex flex-col gap-1.5 border-t border-line pt-3">
      <b className="text-[11px] tracking-[0.04em] text-muted uppercase">{title}</b>
      {rows.map(([k, v]) => (
        <div key={k} className="flex items-baseline gap-2 text-[13px]"><span className="mr-auto text-muted">{k}</span><b className="text-right text-ink">{v}</b></div>
      ))}
    </div>
  );
}

export function SemesterCard({ semester: s, courses, skills, spi, maxCredits, done, selected, onSelect, details, onRemove, adder, skillAdder, addedSkills, footer }: {
  semester: PlanSemester;
  /** The semester's courses, or the draft list while this semester is being edited. */
  courses: PlanCard[];
  skills: Skill[];
  spi: string;
  maxCredits: number;
  done: (code: string) => string[];
  selected: Selection | null;
  /** Pin or unpin a row's card. */
  onSelect: (s: Selection | null) => void;
  details: (s: Selection) => React.ReactNode;
  /** The "Add skill" control while editing. */
  skillAdder?: React.ReactNode;
  /** Skills added in this edit, not saved yet. */
  addedSkills?: React.ReactNode;
  onRemove?: (code: string) => void;
  adder?: React.ReactNode;
  footer?: React.ReactNode;
}) {
  const now = s.state === "now", past = s.state === "completed", planned = s.state === "suggested";
  const core = courses.filter((c) => !c.elective), electives = courses.filter((c) => c.elective);
  const credits = courses.reduce((a, c) => a + c.credits, 0);
  const openCredits = s.open.reduce((a, c) => a + c.credits, 0);
  const total = credits + openCredits;
  const classHours = Math.round(courses.reduce((a, c) => a + c.weeklyHours, 0) * 10) / 10;
  const untimed = courses.filter((c) => !c.weeklyHours).length;
  const percent = semesterPercent(s, done);
  const skillHours = Math.round(skills.reduce((a, k) => a + k.hoursAWeek, 0) * 10) / 10;

  const unpin = useCallback(() => onSelect(null), [onSelect]);
  const over = (sel: Selection, label: string, button: React.ReactNode) => (
    <RowOverlay pinned={selected?.id === sel.id} onUnpin={unpin} label={label} details={() => details(sel)}>{button}</RowOverlay>
  );
  const pin = (sel: Selection) => () => onSelect(selected?.id === sel.id ? null : sel);
  const row = (id: string) => {
    const on = selected !== null && selected.id === id;
    return {
      className: cn(ROW, "bg-surface", on ? "border-2 border-ink" : planned ? "" : "border-[1.5px] border-line"),
      style: planned && !on ? SUGGESTED : undefined,
    };
  };
  const course = (c: PlanCard) => (
    <li key={c.id} className="flex items-center gap-1.5">
      {over({ kind: "course", semester: s.number, id: c.id }, c.title, <button type="button" onClick={pin({ kind: "course", semester: s.number, id: c.id })} aria-label={`Open ${c.title}`} aria-expanded={selected?.id === c.id} {...row(c.id)}>
        <span translate="no" className={TAG}>{c.code}</span>
        <span className={cn("mr-auto flex min-w-0 items-center gap-2", onRemove && "flex-wrap gap-y-1")}>
          <b className="text-sm sm:truncate">{c.title}</b>
          {c.elective && <span className="flex-none rounded-full border border-line-strong px-2 text-[11px] font-bold text-sub">Elective</span>}
        </span>
        <span className={cn("flex flex-col items-end text-right text-xs text-muted", onRemove ? "w-[40%] flex-none" : "flex-none")}>
          <span>{c.credits} Credits</span>
          {onRemove && <span>{meetingText(c.meetings)}</span>}
        </span>
        {past && c.grade && <b className="w-7 flex-none text-right text-[13px]">{c.grade}</b>}
        {now && !onRemove && <b className="w-9 flex-none text-right text-[13px]">{coursePercent(c, done(c.code))}%</b>}
      </button>)}
      {onRemove && (
        <button type="button" onClick={() => onRemove(c.code)} aria-label={`Remove ${c.code} from this semester`}
          className="grid size-[26px] flex-none place-items-center rounded-full border border-line-strong bg-surface text-sub hover:border-text"><X aria-hidden className="size-3.5" /></button>
      )}
    </li>
  );

  return (
    <section id={`semester-${s.number}`} aria-label={`Semester ${s.number}`}
      className={cn("relative scroll-mt-20 rounded-2xl bg-surface has-[[data-pop]]:z-[5]", now ? "border border-teal/50 shadow-[0_6px_18px_rgba(63,168,155,0.10)]" : past ? "border border-line" : "shadow-[0_6px_18px_rgba(174,132,230,0.14)]")}
      style={planned ? SUGGESTED : undefined}>
      <div className="grid lg:grid-cols-[220px_minmax(0,1fr)_minmax(0,1fr)]">
        <div className={cn("flex flex-col gap-2 rounded-t-2xl border-line p-4 lg:rounded-tr-none lg:rounded-l-2xl lg:border-r", now ? "bg-teal-soft/50" : "bg-fill")}>
          <div className="flex items-center gap-2">
            <h2 className="mr-auto text-lg font-bold text-ink">Semester {s.number}</h2>
            <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-bold", now ? "border-teal/50 bg-surface text-teal-ink" : past ? "border-line bg-surface text-sub" : "border-[#e2d2f7] bg-[#f4ecfd] text-[#8452c7]")}>
              {now ? "Now" : past ? "Completed" : "✦ Suggested"}
            </span>
          </div>
          <span className="text-xs text-muted">{s.when}{spi ? ` · SPI ${spi}` : ""}{s.week ? ` · ${s.week}` : ""}</span>
          <div className="mt-1 flex items-center gap-2.5">
            <Bar percent={percent} planned={planned} />
            <b className="min-w-9 text-right text-[13px]">{percent}%</b>
          </div>
          {now && <span className="text-[11px] text-muted">From the topics you tick.</span>}
          <div className="mt-1.5 flex flex-col gap-3">
            <div className="flex flex-col gap-1.5 border-t border-line pt-3">
              <b className="text-[11px] tracking-[0.04em] text-muted uppercase">{past ? "Credits earned" : s.unregistered ? "Credits planned" : "Credits selected"}</b>
              <div className="flex items-baseline gap-1.5"><b className="text-xl leading-none">{total}</b>{!past && <span className="text-[13px] text-muted">of {maxCredits} max</span>}</div>
              {!past && <>
                <Bar percent={Math.min(100, Math.round((total / maxCredits) * 100))} />
                <span className="text-xs text-muted">{total > maxCredits ? `Over the limit by ${total - maxCredits} credits` : `${maxCredits - total} credits left`}</span>
              </>}
            </div>
            <Facts title="Courses" rows={[["Courses", core.length], ["Electives", electives.length + s.open.length],
              ...(past ? [] : [["Official class hours", !courses.length || untimed === courses.length ? "Not published" : `${classHours} hrs a week${untimed ? ` (${untimed} not set)` : ""}`] as [string, string]])]} />
            {now && <Facts title="Skills" rows={[["Skills", skills.length], ["Dedicated hours", `${skillHours} hrs a week`]]} />}
          </div>
        </div>

        <div className="flex min-w-0 flex-col gap-2 px-4 py-3.5">
          <div className="flex flex-wrap items-baseline gap-2">
            <h3 className={LABEL}>Courses</h3><span className="text-xs text-muted">{core.length} core · {total} credits</span>
            {s.unregistered && <span className="ml-auto rounded-full border border-line-strong px-2 text-[11px] font-bold text-sub">Not yet registered</span>}
          </div>
          <ul className="grid grid-cols-1 gap-2">{core.map(course)}</ul>
          {(electives.length > 0 || s.open.length > 0 || onRemove) && (
            <div className="mt-1.5 flex flex-col gap-2 border-t border-dashed border-line-strong pt-3">
              <div className="flex items-baseline gap-2"><h3 className={LABEL}>Electives</h3><span className="text-xs text-muted">{electives.length + s.open.length}</span></div>
              <ul className="grid grid-cols-1 gap-2">
                {electives.map(course)}
                {s.open.map((o) => (
                  <li key={o.id}>
                    {over({ kind: "open", semester: s.number, id: o.id }, o.title, <button type="button" onClick={pin({ kind: "open", semester: s.number, id: o.id })} {...row(o.id)}>
                      <span className={TAG}>Open</span>
                      <b className="mr-auto min-w-0 truncate text-sm">{o.title}</b>
                      <span className="flex-none text-xs text-muted">{o.credits} Credits</span>
                    </button>)}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {adder}
        </div>

        <div className="flex min-w-0 flex-col gap-2 rounded-b-2xl border-line bg-fill px-4 py-3.5 lg:rounded-bl-none lg:rounded-r-2xl lg:border-l">
          <div className="flex items-baseline gap-2">
            <h3 className={LABEL}>Skills</h3>
            {now && <span className="text-xs text-muted">{skills.length} {skills.length === 1 ? "skill" : "skills"} · {skillHours} hrs a week</span>}
          </div>
          {now && skills.length > 0 ? (
            <ul className="grid grid-cols-1 gap-2">
              {skills.map((k) => (
                <li key={k.id}>
                  {over({ kind: "skill", id: k.id }, k.title, <button type="button" onClick={pin({ kind: "skill", id: k.id })} aria-label={`Open ${k.title}`} aria-expanded={selected?.id === k.id} {...row(k.id)}>
                    <CircleDot aria-hidden className="size-4 flex-none text-sub" />
                    <b className="mr-auto min-w-0 truncate text-sm">{k.title}</b>
                    <b className="flex-none text-[13px]">{k.percent}%</b>
                  </button>)}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-[13px] text-muted">{past ? "No skills on record for this semester" : now ? "No study items this fortnight" : "Polaris picks skills when the semester starts"}</p>
          )}
          {addedSkills}
          {skillAdder}
        </div>
      </div>
      {footer}
    </section>
  );
}
