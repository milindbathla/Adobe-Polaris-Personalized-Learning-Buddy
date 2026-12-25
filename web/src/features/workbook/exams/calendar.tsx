"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { useState } from "react";
import type { Tint } from "../shared/ui";
import type { ExamDetail } from "../types";

const ARROW = "grid size-7 place-items-center rounded-full border border-line-strong text-sub hover:bg-hover";

/** Month view starting at the first exam's month, Monday first. `exams` is sorted, so the first is next up. */
export function ExamCalendar({ exams, tintOf, selectedId, onSelect }: {
  exams: ExamDetail[]; tintOf: (code: string) => Tint; selectedId: string; onSelect: (id: string) => void;
}) {
  const [offsetMonths, setOffsetMonths] = useState(0);
  const start = new Date(exams[0].at);
  const first = new Date(start.getFullYear(), start.getMonth() + offsetMonths, 1);
  const offset = (first.getDay() + 6) % 7;
  const length = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate();
  const monthShort = first.toLocaleString("en-GB", { month: "short" });
  const monthName = first.toLocaleString("en-GB", { month: "long" });
  const inMonth = exams.filter((e) => {
    const at = new Date(e.at);
    return at.getMonth() === first.getMonth() && at.getFullYear() === first.getFullYear();
  });
  const onDay = new Map<number, ExamDetail[]>();
  for (const e of inMonth) onDay.set(new Date(e.at).getDate(), [...(onDay.get(new Date(e.at).getDate()) ?? []), e]);

  return (
    <section className="flex min-w-0 flex-col gap-3 rounded-2xl border border-[#e6e6e6] bg-surface px-[22px] py-5">
      <div className="flex items-center gap-2">
        <b aria-live="polite" className="mr-auto text-base font-extrabold text-ink">{monthName} {first.getFullYear()}</b>
        <button type="button" aria-label="Previous month" onClick={() => setOffsetMonths(offsetMonths - 1)} className={ARROW}><ChevronLeft aria-hidden className="size-4" /></button>
        <button type="button" aria-label="Next month" onClick={() => setOffsetMonths(offsetMonths + 1)} className={ARROW}><ChevronRight aria-hidden className="size-4" /></button>
      </div>
      <div className="grid grid-cols-7 gap-y-1.5 text-center">
        {["M", "T", "W", "T", "F", "S", "S"].map((d, i) => <span key={i} className="text-[12px] font-bold text-muted">{d}</span>)}
      </div>
      <div className="grid flex-1 grid-cols-7 content-evenly gap-y-2.5">
        {Array.from({ length: offset }, (_, i) => <span key={`pad-${i}`} />)}
        {Array.from({ length }, (_, i) => {
          const day = onDay.get(i + 1);
          if (!day) return <span key={i} className="grid size-[38px] place-items-center justify-self-center rounded-full text-sm text-sub">{i + 1}</span>;
          // two exams on one day: each click moves to the next of them
          const at = day.findIndex((e) => e.id === selectedId);
          const exam = day[(at + 1) % day.length];
          const tint = tintOf(exam.courseCode);
          const on = at >= 0;
          const next = day.includes(exams[0]);
          return (
            <button key={i} type="button" onClick={() => onSelect(exam.id)} aria-pressed={on} title={day.map((e) => (e.courseCode === "TERM" ? e.name : e.courseCode)).join(", ")}
              aria-label={`${i + 1} ${monthShort}, ${day.map((e) => (e.courseCode === "TERM" || e.name.startsWith(e.courseCode) ? e.name : `${e.courseCode} ${e.name}`)).join(" and ")}${next ? ", next up" : ""}`}
              className="grid size-[38px] cursor-pointer place-items-center justify-self-center rounded-full text-sm font-extrabold hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
              style={{ background: tint.soft, color: tint.ink, boxShadow: on ? `0 0 0 3px #fff, 0 0 0 5px ${tint.ink}` : undefined }}>
              {i + 1}
            </button>
          );
        })}
      </div>
      <div className="flex items-center gap-3.5 border-t border-fill pt-3 text-xs text-sub">
        <span className="flex items-center gap-1.5"><span className="size-3 rounded-full bg-line" />Exam day</span>
        <span className="flex items-center gap-1.5"><span className="size-3 rounded-full border-2" style={{ borderColor: tintOf((exams.find((e) => e.id === selectedId) ?? exams[0]).courseCode).ink }} />Selected</span>
        <span className="ml-auto">{inMonth.length ? `${inMonth.length} ${inMonth.length === 1 ? "exam" : "exams"}` : "No exams this month"}</span>
      </div>
    </section>
  );
}
