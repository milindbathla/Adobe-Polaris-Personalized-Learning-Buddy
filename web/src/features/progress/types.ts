import type { CourseCode } from "@/types/core";

export interface QuizPoint {
  id: string;
  number: string;
  code: CourseCode;
  topic: string;
  week: number;
  takenAt: string;
  mine: number;
  /** No cohort data exists, so there is no class score. */
  class: number | null;
}

export interface ProgressData {
  student: string;
  /** Programme semester of the current term. */
  semester: number;
  update: { summary: string; changes: { title: string; before: string; after: string; why: string }[];
    /** The plan the banner is about, the one before it (Undo goes back to it), and when it was made. */
    version: number | null; previousVersion: number | null; at: string | null; trigger: string | null };
  /** Minutes of study blocks done, out of the minutes scheduled so far this term. */
  plan: { done: number; total: number };
  /** The next study blocks on the calendar. */
  next: { title: string; at: string }[];
  /** CPI on the academic record; null until a course is graded. */
  cpi: number | null;
  study: { hours: number; delta: number; days: { day: string; hours: number }[] };
  streak: { days: number; last: boolean[] };
  quiz: { average: number; classAverage: number | null; delta: number; points: QuizPoint[] };
  courses: { code: CourseCode; name: string; done: number; total: number; grade: string }[];
  readiness: { value: number; target: string };
  /** Mean mastery estimate (0-100) over the skills with graded answers; null until any skill is tested. */
  curriculum: { value: number | null; skills: number };
  strengths: { title: string; value: number; detail: string }[];
  /** Lowest quiz-based mastery (0-100) among tested skills that are not strengths. */
  needsWork: { name: string; have: number; note: string }[];
  skillGaps: { name: string; have: number; note: string }[];
  gaps: { criterion: string; skillId?: string; need: string; have: string; met: number }[];
  focus: { title: string; why: string; code?: CourseCode; skillId: string;
    /** True when the skill is needed by a career goal; false when only graduation needs it. */
    forGoal: boolean }[];
  /** Assignments on the Workbook: done, on time, early, average score (0-100, of the graded ones). */
  assignments: { total: number; done: number; onTime: number; early: number; average: number | null;
    /** Average score (0-100) of graded assignments sent more than a day early, and of the other graded ones. */
    earlyAverage: number | null; otherAverage: number | null };
  /** Accuracy by question format, from the student's answers. */
  formats: { format: string; label: string; answered: number; accuracy: number }[];
}

export type PeriodKind = "month" | "year" | "overall";

/** Progress over a month, a year or the whole degree (from saved study sessions, quiz results, workbook records and
 *  the planner's academic record). */
export interface PeriodData {
  period: PeriodKind;
  label: string;
  study: { minutes: number; plannedMinutes: number; blocksCreated: number; daysStudied: number; streak: number; bestStreak: number; blocksDone: number; blocksMissed: number;
    byCourse: { code: string; name: string; minutes: number }[] };
  quizzes: { count: number; average: number | null };
  work: { assignments: number; other: number; notes: number };
  month?: { firstWeekday: number; days: { date: string; day: number; minutes: number; quizzes: number }[];
    weeks: { label: string; days: number }[] };
  year?: { months: { key: string; label: string; minutes: number; quizAverage: number | null; quizzes: number; days: number; completion: number | null; future: boolean }[] };
  overall?: {
    programme: string; semester: number; cpi: number | null;
    credits: { done: number; current: number; remaining: number };
    terms: { term: string; label: string; state: "done" | "now" | "planned"; credits: number; courses: number; spi: number | null; studyMinutes: number }[];
    goals: { title: string; progress: number; note: string }[];
    skills: { name: string; value: number }[];
    since: string | null;
  };
}
