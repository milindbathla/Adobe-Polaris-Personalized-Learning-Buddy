/**
 * Semester dates and the course lock: one table, read by the onboarding step, the Courses page and the registration
 * route (which replans). No other source and no fallback: a term not listed here has no window, so nothing is locked.
 *
 * 2027-EVEN and 2027-ODD are the academic calendar's "Classes Commence" and "Classes End" (kb.academic_event, from
 * DOAA calender/Calendar-2027.pdf). The calendar holds no 2026 terms, so those two are the dates Ameer gave
 * (2026-12-06): odd semester 4 Aug to 27 Nov, even semester 3 Jan to 24 May.
 * Dates are [year, month 1-12, day].
 */
export const REGISTRATION_DAYS = 10;
type Ymd = readonly [number, number, number];
export const SEMESTERS: Record<string, { start: Ymd; end: Ymd }> = {
  "2026-EVEN": { start: [2026, 1, 3], end: [2026, 5, 24] },
  "2026-ODD": { start: [2026, 8, 4], end: [2026, 11, 27] },
  "2027-EVEN": { start: [2027, 1, 5], end: [2027, 4, 23] },
  "2027-ODD": { start: [2027, 7, 28], end: [2027, 11, 10] },
};

const DAY = 86_400_000;
const date = ([y, m, d]: Ymd) => new Date(y, m - 1, d);

export interface SemesterWindow {
  term: string;
  start: Date;
  end: Date;
  /** Last day courses can still be added or dropped: the first REGISTRATION_DAYS days of the semester. */
  registrationEnds: Date;
  /** Before the start nothing is locked; after the registration days, and after the semester, the courses are fixed. */
  state: "before" | "registration" | "locked" | "after";
}

/** The window of a planner term such as "2026-ODD"; null for a term the table does not list. */
export function semesterWindow(term: string, now = new Date()): SemesterWindow | null {
  const row = SEMESTERS[term];
  if (!row) return null;
  const start = date(row.start);
  const end = date(row.end);
  const registrationEnds = new Date(start.getTime() + (REGISTRATION_DAYS - 1) * DAY);
  const day = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const state = day < start ? "before" : day <= registrationEnds ? "registration" : day <= end ? "locked" : "after";
  return { term, start, end, registrationEnds, state };
}

/** True once the registration days are over: this semester's courses can no longer change. */
export const coursesLocked = (w: SemesterWindow | null) => !!w && (w.state === "locked" || w.state === "after");
