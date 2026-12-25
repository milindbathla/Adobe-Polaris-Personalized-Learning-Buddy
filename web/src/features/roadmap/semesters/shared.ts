import type { CSSProperties } from "react";
import type { PlanCard, PlanItem, PlanSemester } from "../types";

/** The board's gradient edge for what Buddy suggests. */
export const SUGGESTED: CSSProperties = {
  border: "1px solid transparent",
  background: "linear-gradient(var(--color-surface), var(--color-surface)) padding-box, linear-gradient(120deg, #d3b8f2 0%, #ae84e6 55%, #7479dd 100%) border-box",
};
export const TAG = "flex-none rounded-md bg-fill px-[7px] py-0.5 text-[11px] font-extrabold text-sub";
export const LABEL = "text-[12px] font-bold tracking-[0.04em] text-muted uppercase";
export const ROW = "flex min-h-11 w-full min-w-0 items-center gap-2.5 rounded-[10px] px-3 py-1.5 text-left shadow-[0_1px_3px_rgba(0,0,0,0.04)]";
export const PILL = "inline-flex h-9 items-center gap-1.5 rounded-full border border-line-strong bg-surface px-3.5 text-sm font-bold whitespace-nowrap text-text shadow-[0_1px_2px_rgba(0,0,0,0.05)] hover:border-text disabled:opacity-50";
export const DARK = "inline-flex h-9 items-center justify-center gap-1.5 rounded-full bg-[#292929] px-4 text-sm font-bold whitespace-nowrap text-white shadow-[0_4px_12px_rgba(41,41,41,0.2)] disabled:opacity-50";

/** A skill the study blocks of the coming fortnight work on. */
export interface Skill {
  id: string;
  title: string;
  note?: string;
  percent: number;
  hoursAWeek: number;
  items: PlanItem[];
}

export function skillsFrom(items: PlanItem[]): Skill[] {
  return items.filter((i) => i.pillar === "skills" && !i.parentId).map((s) => {
    const mine = items.filter((i) => i.parentId === s.id);
    const ms = mine.reduce((a, i) => a + Date.parse(i.end) - Date.parse(i.start), 0);
    // the planner's weekly plan covers a fortnight
    return { id: s.id, title: s.title === "Other" ? "Other study" : s.title, note: s.note, percent: s.progress, hoursAWeek: Math.round(ms / 3_600_000 / 2 * 10) / 10, items: mine };
  });
}

/** Share of a course's topics the student has ticked. */
export const coursePercent = (c: PlanCard, ticked: string[]) =>
  c.topics?.length ? Math.round((c.topics.filter((t) => ticked.includes(t)).length / c.topics.length) * 100) : 0;

export const semesterPercent = (s: PlanSemester, done: (code: string) => string[]) =>
  s.state === "completed" ? 100 : s.state === "suggested" || !s.courses.length ? 0
    : Math.round(s.courses.reduce((a, c) => a + coursePercent(c, done(c.code)), 0) / s.courses.length);

const DAYS: Record<string, string> = { MON: "Mon", TUE: "Tue", WED: "Wed", THU: "Thu", FRI: "Fri", SAT: "Sat", SUN: "Sun" };
export type Meeting = PlanCard["meetings"][number];

export function meetingText(meetings: Meeting[]) {
  if (!meetings.length) return "Time to be set";
  const byTime = new Map<string, string[]>();
  for (const m of meetings) {
    const k = `${m.start} to ${m.end}`;
    byTime.set(k, [...new Set([...(byTime.get(k) ?? []), DAYS[m.day] ?? m.day])]);
  }
  return [...byTime].map(([time, days]) => `${days.join(", ")} · ${time}`).join("; ");
}

/** Codes of the courses whose class times overlap these. */
export const clashes = (meetings: Meeting[], others: { code: string; meetings: Meeting[] }[]) =>
  others.filter((o) => o.meetings.some((a) => meetings.some((b) => a.day === b.day && a.start < b.end && b.start < a.end))).map((o) => o.code);
