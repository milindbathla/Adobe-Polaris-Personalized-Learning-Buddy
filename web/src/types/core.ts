/** Entities shared across screens. Screen-only types live in each feature folder. */
/** A catalogue course code, e.g. "CS201". */
export type CourseCode = string;

export interface User {
  name: string;
  firstName: string;
  initials: string;
  email: string;
  rollNumber: string;
  university: string;
  programme: string;
  semester: number;
  /** CPI on the student's record (given at onboarding or read from the gradesheet); null when there is none yet. */
  cpi: number | null;
  /** Signed-in synthetic student. */
  studentId: string;
  /** Calendar week of the current term (terms start in January and July; the KB has no teaching-week dates). */
  week: number;
  totalWeeks: number;
  /** The active goal profile and how close the essential skills are to target. */
  goal: { title: string; by: string; year: number; totalYears: number; percent: number };
}

export interface Course {
  code: CourseCode;
  name: string;
  shortName: string;
}

export type AssignmentStatus = "notStarted" | "inProgress" | "submitted" | "late" | "graded";

export interface Deliverable {
  id: string;
  text: string;
  done: boolean;
}

export interface Assignment {
  id: string;
  courseCode: CourseCode;
  week: number;
  shortName: string;
  title: string;
  dueAt: string;
  /** No due date was set; `dueAt` then holds the day it was added. */
  noDue?: boolean;
  submittedAt?: string;
  status: AssignmentStatus;
  grade?: string;
  deliverables: Deliverable[];
}

export interface Exam {
  id: string;
  courseCode: CourseCode;
  name: string;
  at: string;
  readiness: number;
}
