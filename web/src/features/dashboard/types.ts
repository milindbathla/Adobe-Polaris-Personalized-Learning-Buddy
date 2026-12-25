export interface ResumeItem {
  id: string;
  kind: "course" | "chat" | "skill" | "quiz";
  context: string;
  title: string;
  progress?: number;
  progressLabel?: string;
  meta?: string;
  action: string;
  href?: string;
}

/** Positions are percentages of the visible time range. */
export interface GanttRow {
  id: string;
  title: string;
  subtitle: string;
  href: string;
  /** Text alternative for the bar and markers. */
  summary: string;
  /** Dates with clock times, for the hover card. */
  when?: string;
  bar?: { from: number; to: number; progress: number; clippedStart: boolean; openEnd: boolean };
  markers: { at: number; filled: boolean; label?: string }[];
}

export interface ScheduleView {
  heading: string;
  range: string;
  summary: string;
  columns: { top: string; bottom: string; current: boolean; hatched: boolean }[];
  classTotal: string;
  /** Classes per column. */
  classes: number[];
  /** Each class session at its time, as percentages of the view's range (the Day tab draws these). */
  sessions?: { title: string; from: number; to: number; time?: string }[];
  now: { at: number; label: string };
  groups: { key: "deadlines" | "exams" | "studyPlan" | "personal"; label: string; rows: GanttRow[] }[];
}

export interface Schedule {
  /** Seven days from the requested day: the Day tab is cut from this. */
  week: ScheduleView;
  /** The calendar week (Monday to Sunday) holding that day: the Week tab, aligned with the Month tab's weeks. */
  calendarWeek: ScheduleView;
  month: ScheduleView;
}

export interface AssignmentRow {
  id: string;
  title: string;
  meta: string;
  dueToday: boolean;
  /** Kept in the workbook; the others are calendar deadlines. */
  workbook?: boolean;
}

export interface Goal {
  id: string;
  title: string;
  progress: number;
  note: string;
}

export interface SemesterCourse {
  code: string;
  name: string;
  topicsTotal: number;
  topicsDone: number;
  grade?: string;
  /** Completed semesters: credits of the course, and whether its grade counts towards SPI (false for S, X, audit, missing). */
  credits?: number;
  counted?: boolean;
  nextUp?: string;
}

export interface Semester {
  n: number;
  /** Set when the record's term falls before semester 1 (it disagrees with the stated year): shown instead of the number. */
  termName?: string;
  from: string;
  to: string;
  status: "completed" | "current" | "planned";
  spi?: string;
  /** Completed semesters: running CPI up to and including this semester. */
  cpi?: string;
  courses: SemesterCourse[];
  facts: { label: string; value: string }[];
}

export interface Roadmap {
  headline: string;
  yearLabel: string;
  semesters: Semester[];
}
