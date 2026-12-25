import type { Assignment, Course, CourseCode, Exam } from "@/types/core";

export interface Week {
  n: number;
  range: string;
  /** The week that contains today. */
  current?: boolean;
}

export type ResourceKind = "File" | "Video" | "Reading" | "Paper" | "Link";

export interface Resource {
  title: string;
  kind: ResourceKind;
  meta: string;
}

export interface Note {
  id: string;
  title: string;
  date: string;
  pages: number;
  tag: "Class" | "Practice" | "Doubt";
  resourceCount: number;
  body: string;
  resources: Resource[];
}

export interface NoteFolder {
  id: string;
  column: "courses" | "skills";
  label: string;
  title: string;
  week: number;
  resourceCount: number;
  updated: string;
  notes: Note[];
}

export interface NotesData {
  weeks: Week[];
  folders: NoteFolder[];
}

export interface AssignmentDetail {
  weight: string;
  estimate: string;
  scheduledFor: string;
  format: string;
  prerequisites: string[];
  resources: Resource[];
}

export interface AssignmentsData {
  weeks: Week[];
  courses: Course[];
  assignments: Assignment[];
  detail: AssignmentDetail;
}

interface QuizBase {
  id: string;
  /** Written from the student's notes: practice only, mastery does not move. */
  fromNotes?: boolean;
  courseCode: CourseCode;
  week: number;
  number: string;
  topic: string;
}

export interface TodoQuiz extends QuizBase {
  status: "todo";
  kind: "graded" | "quiz"; // D79: every quiz counts towards mastery; practice sets are separate
  questionCount: number;
  minutes: number;
  level: "Easy" | "Medium" | "Hard";
  availability: string;
  covers: { name: string; count: number }[];
  sources: Resource[];
  /** Who put it on the Quizzes tab: the buddy (an agent tool call) or the student ("+ New quiz"). */
  addedBy?: "buddy" | "you";
  /** mcq | numeric | code | mixed. */
  format?: string;
  dueAt?: string | null;
}

export interface TakenQuiz extends QuizBase {
  status: "taken";
  score: number;
  takenAt: string;
}

export type Quiz = TodoQuiz | TakenQuiz;

export interface QuizzesData {
  weeks: Week[];
  courses: Course[];
  quizzes: Quiz[];
}

/** A taken quiz's stored result. Null where no service holds the value (there is no cohort data, so no class
 *  figures or ranks; no earlier attempt, no delta; no misconception, no tip). */
export interface QuizResult {
  score: number;
  classAverage: number | null;
  firstAttemptDelta: number | null;
  accuracy: number;
  timeTaken: string;
  rank: string | null;
  parts: { name: string; mine: number; class: number | null }[];
  questions: { n: number; title: string; correct: boolean; seconds?: number; feedback?: string | null; given?: string | null; answer?: string | null }[];
  trend: { quizId: string; label: string; mine: number; class: number | null }[];
  tip: string | null;
}

export interface Topic {
  name: string;
  /** 1 (weakest) to 5. */
  strength: number;
  accuracy: number;
  lastPractised: string;
}

export interface ExamDetail extends Exam {
  until: string;
  courseName: string;
  room: string;
  duration: string;
  /** Null: no service stores exam marks. */
  marks: number | null;
  syllabus: string;
  quizId: string;
  topics: Topic[];
  plan: { at: string; title: string; detail: string }[];
  past: { label: string; score: number }[];
}

/** Null where no service stores the records (notes, assignments). */
export interface WorkbookCounts {
  notes: number | null;
  noteFolders: number | null;
  notesUpdated: string | null;
  cardsDue: number | null;
  assignmentsDue: number | null;
  quizzes: number;
  exams: number;
}
