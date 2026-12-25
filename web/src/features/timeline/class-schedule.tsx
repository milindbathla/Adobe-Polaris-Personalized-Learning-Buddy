"use client";

import { ArrowLeft, Pencil, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { notify } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";

type Kind = "lecture" | "tutorial" | "lab";
type Day = "MO" | "TU" | "WE" | "TH" | "FR" | "SA";
interface ClassEntry { eventId: string; courseCode: string | null; title: string; kind: Kind; days: Day[]; start: string; end: string }
export interface Classes { classes: ClassEntry[]; courses: { code: string; title: string }[] }
/** One weekly time of a course: the calendar events behind it (one weekly event, or one per date) and their weekdays. */
interface Slot { key: string; kind: Kind; start: string; end: string; days: Day[]; ids: string[] }
interface Draft { kind: Kind; days: Day[]; start: string; end: string }

const DAYS: [Day, string][] = [["MO", "Mon"], ["TU", "Tue"], ["WE", "Wed"], ["TH", "Thu"], ["FR", "Fri"], ["SA", "Sat"]];
const KINDS: [Kind, string][] = [["lecture", "Lecture"], ["tutorial", "Tutorial"], ["lab", "Lab"]];
const NEW: Draft = { kind: "lecture", days: [], start: "09:00", end: "10:00" };
/** JavaScript getDay() for each RRULE day. */
const JS_DAY: Record<Day, number> = { MO: 1, TU: 2, WE: 3, TH: 4, FR: 5, SA: 6 };
export const FIELD = "h-10 w-full rounded-lg border border-line-strong bg-surface px-3 text-sm font-medium text-ink focus:border-ink";
const CHIP = "h-8 min-w-12 rounded-full border px-3 text-[13px] font-bold";
export const chip = (on: boolean) => cn(CHIP, on ? "border-ink bg-ink text-white" : "border-line-strong text-text hover:bg-fill");

const kindName = (k: Kind) => KINDS.find(([x]) => x === k)![1];
const dayNames = (days: Day[]) => DAYS.filter(([d]) => days.includes(d)).map(([, l]) => l).join(", ");

/** Local date and time with the browser's zone offset ("2026-12-03T09:00:00+05:30"): the calendar refuses naive times. */
function localIso(d: Date) {
  const pad = (n: number) => String(Math.abs(n)).padStart(2, "0");
  const off = -d.getTimezoneOffset();
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:00`
    + `${off >= 0 ? "+" : "-"}${pad(Math.trunc(off / 60))}:${pad(off % 60)}`;
}

/** The first session: the earliest chosen weekday from today on, at the chosen times. */
function firstSession({ days, start, end }: Draft) {
  const now = new Date();
  for (let i = 0; i < 7; i++) {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + i);
    if (!days.some((x) => JS_DAY[x] === d.getDay())) continue;
    const [sh, sm] = start.split(":").map(Number);
    const [eh, em] = end.split(":").map(Number);
    return { firstStart: localIso(new Date(d.getFullYear(), d.getMonth(), d.getDate(), sh, sm)),
      firstEnd: localIso(new Date(d.getFullYear(), d.getMonth(), d.getDate(), eh, em)) };
  }
  return null;
}

/** A weekly event names its days in its rule; the seeded one-per-date events have none, so the date is read from the id
 *  suffix ("evt_class_CHE201_0803" is 3 Aug of this year). */
function meetingDays(c: ClassEntry): Day[] {
  if (c.days.length) return c.days;
  const m = /_(\d{2})(\d{2})$/.exec(c.eventId);
  if (!m) return [];
  const d = new Date(new Date().getFullYear(), Number(m[1]) - 1, Number(m[2]));
  return DAYS.filter(([code]) => JS_DAY[code] === d.getDay()).map(([code]) => code);
}

function slotsOf(classes: ClassEntry[]) {
  const slots = new Map<string, Slot>();
  for (const c of classes) {
    const key = [c.kind, c.start, c.end].join("|");
    const slot = slots.get(key) ?? { key, kind: c.kind, start: c.start, end: c.end, days: [], ids: [] };
    slot.ids.push(c.eventId);
    slot.days = DAYS.map(([d]) => d).filter((d) => slot.days.includes(d) || meetingDays(c).includes(d));
    slots.set(key, slot);
  }
  return [...slots.values()].sort((a, b) => a.start.localeCompare(b.start));
}

/** Courses of this semester that still have no class time. */
export const coursesWithoutClasses = (data: Classes) => data.courses.filter((c) => !data.classes.some((x) => x.courseCode === c.code));

/** How many of this semester's courses have no class time yet. */
export function useMissingClasses() {
  const { data } = useApi<Classes>("/api/timeline/classes");
  return data ? coursesWithoutClasses(data).length : 0;
}

/**
 * The student's weekly class timetable, course by course. The KB has no class times, so the student enters them; each
 * one becomes a repeating busy event on their calendar, so study blocks are planned around it.
 */
export function ClassSchedule() {
  const state = useApi<Classes>("/api/timeline/classes");
  if (!state.data) {
    return state.error ? <ErrorState message={state.error} onRetry={state.retry} /> : <LoadingState label="Loading your classes…" />;
  }
  const { courses, classes } = state.data;
  const left = coursesWithoutClasses(state.data).length;
  const other = classes.filter((c) => !courses.some((x) => x.code === c.courseCode));
  const list = [...courses, ...[...new Set(other.map((c) => c.courseCode ?? ""))].map((code) => ({ code, title: "Not in this semester’s plan" }))];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <div className="mr-auto">
          <h2 className="text-xl font-extrabold text-ink">Class schedule</h2>
          <p aria-live="polite" className="text-sm text-sub">
            {!courses.length ? "No courses in this semester’s plan."
              : left ? `${courses.length - left} of ${courses.length} courses have class times. Polaris plans study around them.`
              : "Every course has class times. You can change them here."}
          </p>
        </div>
        <Link href={ROUTES.timeline} className="flex h-9 items-center gap-1.5 rounded-full border border-line-strong px-3.5 text-[13px] font-bold text-text hover:bg-fill">
          <ArrowLeft aria-hidden className="size-4" />Back to timeline
        </Link>
      </div>
      <ul className="grid gap-4 lg:grid-cols-2">
        {list.map((course) => (
          <CourseClasses key={course.code} course={course} classes={classes} reload={state.retry}
            mine={classes.filter((c) => (c.courseCode ?? "") === course.code)} canAdd={courses.some((c) => c.code === course.code)} />
        ))}
      </ul>
    </div>
  );
}

function CourseClasses({ course, classes, mine, canAdd, reload }: {
  course: { code: string; title: string }; classes: ClassEntry[]; mine: ClassEntry[]; canAdd: boolean; reload: () => void;
}) {
  const slots = slotsOf(mine);
  /** The slot being changed, "new" for another time, or null; a course with no time yet shows the empty form. */
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>(NEW);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  /** The overlapping entry the student has been warned about; saving it again keeps it anyway. */
  const warned = useRef("");
  const open = canAdd && (editing !== null || !slots.length);

  const remove = (ids: string[]) => api(`/api/timeline/classes?eventId=${ids.map(encodeURIComponent).join(",")}`, { method: "DELETE" });

  async function run(call: () => Promise<unknown>, done: string) {
    setBusy(true);
    setError("");
    try {
      await call();
      notify(done, "success");
    } catch (e) {
      setError(e instanceof ApiError && e.detail ? e.detail : "Couldn’t save. Try again.");
      setBusy(false);
      return false;
    }
    setBusy(false);
    reload();
    // the button above and every card that reads the calendar reload (useApi listens for this)
    window.dispatchEvent(new Event("buddy:changed"));
    return true;
  }

  function start(slot?: Slot) {
    setEditing(slot ? slot.key : "new");
    setDraft(slot ? { kind: slot.kind, days: slot.days, start: slot.start, end: slot.end } : NEW);
    setError("");
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const old = slots.find((s) => s.key === editing);
    if (!draft.days.length) return setError("Pick at least one day.");
    if (draft.end <= draft.start) return setError("The end time must be after the start time.");
    const others = classes.filter((c) => !old?.ids.includes(c.eventId));
    const clash = others.filter((c) => c.start < draft.end && draft.start < c.end && meetingDays(c).some((d) => draft.days.includes(d)));
    if (clash.some((c) => c.courseCode === course.code && c.kind === draft.kind && c.start === draft.start && c.end === draft.end)) {
      return setError("That class is already on your timetable at this time.");
    }
    const entry = [draft.kind, draft.days.join(), draft.start, draft.end].join("|");
    if (clash.length && warned.current !== entry) {
      warned.current = entry;
      return setError(`This overlaps ${[...new Set(clash.map((c) => c.title))].join(", ")}. Press Save again to keep it anyway.`);
    }
    const first = firstSession(draft);
    if (!first) return setError("Pick at least one day.");
    const saved = await run(async () => {
      // the new time goes on first: if removing the old one fails, nothing is lost
      await api("/api/timeline/classes", { method: "POST", body: JSON.stringify({ courseCode: course.code, kind: draft.kind, days: draft.days, ...first }) });
      if (old) await remove(old.ids);
    }, `${course.code} ${draft.kind} saved`);
    if (saved) setEditing(null);
  }

  return (
    <li className="flex flex-col gap-3 rounded-2xl border border-line bg-surface p-4">
      <div className="flex items-start gap-3">
        <h3 className="mr-auto min-w-0 text-base font-extrabold text-ink">
          {course.code || "Other classes"}
          <span className="block text-[13px] font-medium text-sub">{course.title}</span>
        </h3>
        {!slots.length && <span className="rounded-full bg-accent px-2.5 py-0.5 text-[12px] font-bold whitespace-nowrap text-white">No class times yet</span>}
      </div>

      {slots.length > 0 && (
        <ul className="grid gap-1.5">
          {slots.map((s) => (
            <li key={s.key} className="flex items-center gap-2 rounded-xl bg-fill px-3 py-2">
              <span className="min-w-0 flex-1">
                <b className="block text-sm text-ink">{kindName(s.kind)}</b>
                <span className="block text-[13px] text-sub">{dayNames(s.days)} · {s.start} to {s.end}</span>
              </span>
              {canAdd && (
                <button type="button" aria-label={`Edit ${course.code} ${s.kind}, ${dayNames(s.days)} at ${s.start}`} disabled={busy} onClick={() => start(s)}
                  className="grid size-8 place-items-center rounded-full text-sub hover:bg-hover hover:text-ink disabled:opacity-40">
                  <Pencil aria-hidden className="size-4" />
                </button>
              )}
              <button type="button" aria-label={`Remove ${course.code} ${s.kind}, ${dayNames(s.days)} at ${s.start}`} disabled={busy}
                onClick={() => void run(() => remove(s.ids), `${course.code} ${s.kind} removed`)}
                className="grid size-8 place-items-center rounded-full text-sub hover:bg-hover hover:text-ink disabled:opacity-40">
                <Trash2 aria-hidden className="size-4" />
              </button>
            </li>
          ))}
        </ul>
      )}

      {open ? (
        <form onSubmit={(e) => void save(e)} aria-label={`${course.code} class time`} className="grid gap-3">
          <div role="group" aria-label="Type" className="flex flex-wrap gap-2">
            {KINDS.map(([k, label]) => (
              <button key={k} type="button" aria-pressed={draft.kind === k} onClick={() => setDraft({ ...draft, kind: k })} className={chip(draft.kind === k)}>{label}</button>
            ))}
          </div>
          <div role="group" aria-label="Days" className="flex flex-wrap gap-2">
            {DAYS.map(([d, label]) => {
              const on = draft.days.includes(d);
              return (
                <button key={d} type="button" aria-pressed={on} className={chip(on)}
                  onClick={() => setDraft({ ...draft, days: on ? draft.days.filter((x) => x !== d) : [...draft.days, d] })}>{label}</button>
              );
            })}
          </div>
          <div className="grid grid-cols-2 gap-3">
            <label className="grid gap-1 text-[13px] font-bold text-ink">Starts
              <input type="time" className={FIELD} value={draft.start} onChange={(e) => setDraft({ ...draft, start: e.target.value })} required />
            </label>
            <label className="grid gap-1 text-[13px] font-bold text-ink">Ends
              <input type="time" className={FIELD} value={draft.end} onChange={(e) => setDraft({ ...draft, end: e.target.value })} required />
            </label>
          </div>
          {error && <p role="alert" className="text-[13px] font-semibold text-ink">{error}</p>}
          <div className="flex justify-end gap-2">
            {slots.length > 0 && <Button variant="secondary" size="sm" type="button" onClick={() => { setEditing(null); setError(""); }}>Cancel</Button>}
            <Button variant="accent" size="sm" type="submit" disabled={busy}>{busy ? "Saving…" : "Save class time"}</Button>
          </div>
        </form>
      ) : (
        <>
          {error && <p role="alert" className="text-[13px] font-semibold text-ink">{error}</p>}
          {canAdd && (
            <button type="button" onClick={() => start()} className="flex h-9 items-center gap-1.5 self-start rounded-full border border-line-strong px-3.5 text-[13px] font-bold text-text hover:bg-fill">
              <Plus aria-hidden className="size-4" />Add another time
            </button>
          )}
        </>
      )}
    </li>
  );
}
