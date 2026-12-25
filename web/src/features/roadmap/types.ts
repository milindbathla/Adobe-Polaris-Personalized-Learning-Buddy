import type { CourseCode } from "@/types/core";

export type PillarId = "degree" | "skills" | "projects" | "experience" | "career";

export interface Pillar {
  id: PillarId;
  label: string;
  short: string;
}

/** One step of the goal plan. Map, Gantt and Timeline are all drawn from this list. */
export interface PlanItem {
  id: string;
  pillar: PillarId;
  parentId?: string;
  kind: string;
  title: string;
  note?: string;
  start: string;
  /** Exclusive end. */
  end: string;
  progress: number;
  difficulty: 1 | 2 | 3;
  /** Set only for courses that have a course page. */
  courseCode?: CourseCode;
  current?: boolean;
  /** Proposed by Buddy, not yet part of the plan. */
  suggested?: boolean;
  leadsTo?: string;
  resources?: string[];
  /** Planner ids of a recommended study item; only these can be marked done or removed through the planner. */
  refId?: string;
  /** The video, for a recommended NPTEL lecture. */
  watchUrl?: string;
  recId?: string;
  /** The study block on the calendar for a recommended item (its dates can be moved). */
  eventId?: string;
}

export interface Span {
  label: string;
  start: string;
  end: string;
}

export interface Plan {
  pillars: Pillar[];
  /** First day of the month the goal is due. */
  goalAt: string;
  items: PlanItem[];
  /** Columns of the Gantt axis. */
  terms: Span[];
  /** Groups of the Timeline view. */
  periods: Span[];
  /** The active goal profile (shown at the root of the map and in the drawer trail). */
  goal: { title: string; by: string; percent: number };
}

export type Ring = "alumni" | "industry" | "research";

export interface Person {
  id: string;
  name: string;
  initials: string;
  ring: Ring;
  role: string;
  why: string;
  site: string;
  reasons: string[];
  /** Ids of goal plan items this person helps with. */
  helps: string[];
  firstStep: string;
  /** Position on the people map, degrees clockwise from the top. */
  angle: number;
  /** When the student marked them as reached out (or followed). */
  markedAt?: string;
  warmIntro?: boolean;
}

export interface Network {
  /** The student's initials. */
  you: string;
  people: Person[];
  /** Ids for "Who to reach next", best fit first. */
  next: string[];
  warmIntroTarget: number;
  monthlyAim: number;
}

/** One course on a semester card. */
export interface PlanCard {
  id: string;
  code: string;
  title: string;
  credits: number;
  elective: boolean;
  slot?: string;
  grade?: string;
  why?: string;
  /** Name of the skill gap the planner chose it for. */
  builds?: string;
  /** Syllabus topics; sent for this semester's courses, so their progress can be counted. */
  topics?: string[];
  /** Published class times; empty when the offerings do not cover the term. */
  meetings: { day: string; start: string; end: string }[];
  weeklyHours: number;
}

export interface PlanSemester {
  number: number;
  term: string;
  when: string;
  state: "completed" | "now" | "suggested";
  /** Set on this semester when nothing is registered yet: its courses are the plan's. */
  unregistered?: boolean;
  percent: number;
  /** Dates from the term table, e.g. "4 Aug to 27 Nov 2026"; absent for a term it does not list. */
  range?: string;
  /** Minutes done over minutes scheduled so far (this semester); null while nothing was due. */
  studyDone?: number | null;
  /** "Week N of M", "Semester ended" or "Starts <date>". */
  week?: string;
  /** Where the student is now: this semester, or the next one between terms. */
  here?: boolean;
  courses: PlanCard[];
  /** Open material the planner added to the term. */
  open: { id: string; title: string; credits: number; why: string }[];
}

export interface SemesterPlan {
  goal: string;
  currentTerm: string;
  maxCredits: number;
  /** The goal's essential skills. */
  goalSkills: string[];
  /** Earlier semesters with nothing on record. */
  missing: number[];
  /** Their months, in the same order as `missing`. */
  missingWhen: string[];
  semesters: PlanSemester[];
}

/** A skill the student could add now: needed, not planned, its prerequisite topics met. */
export interface SkillSuggestion {
  skill_id: string;
  name: string;
  essential: boolean;
  starts_with: string;
  prerequisites: { topic_id: string; name: string }[];
}

export interface SkillSuggestions {
  suggestions: SkillSuggestion[];
  focus_skills: string[];
  excluded_skills: string[];
}
