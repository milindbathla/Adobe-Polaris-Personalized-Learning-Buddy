/**
 * The student workbook over the gateway (workbook/service.py): notes and folders, flashcards, study sessions,
 * assignments and quizzes. Stored in Postgres; every write is audited there with actor=student. The student id comes
 * from the session, never from the browser.
 */
import { BackendError, gateway } from "./client";

const ID = /^[A-Za-z0-9_.:-]{1,80}$/;
const SLOW = { timeoutMs: 420_000 };  // OCR of a long scanned PDF, page by page

export function id(v: unknown, field: string): string {
  if (typeof v !== "string" || !ID.test(v)) throw new BackendError(422, "INVALID_ARGUMENTS", `${field} is invalid`);
  return v;
}

export const optId = (v: unknown, field: string) => (v === undefined || v === null || v === "" ? undefined : id(v, field));

/** One call to /workbook/students/{sid}{path}; writes are sent as the student. */
export function wb<T>(sid: string, method: string, path: string, body?: Record<string, unknown>, query?: Record<string, string | number | boolean | undefined>, slow: boolean | number = false) {
  const q = query ? Object.entries(query).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&") : "";
  const write = method !== "GET";
  return gateway<T>(method, `/workbook/students/${encodeURIComponent(sid)}${path}${q ? `?${q}` : ""}`,
    write ? { ...(body ?? {}), actor: "student" } : undefined,
    typeof slow === "number" ? { timeoutMs: slow } : slow ? SLOW : undefined);
}

export interface Folder { folder_id: string; name: string; color: string; notes: number; updated_at: string; extra?: { kind?: "course" | "skill"; course_code?: string } | null }
export interface NoteRow { note_id: string; folder_id: string | null; title: string; preview: string; course_code: string | null; tags: string[]; created_at: string; updated_at: string; version: number; file_type: string | null; file_pages: number | null; file_size: number | null }
export interface Deck { deck_id: string; title: string; course_code: string; model: string; generated_at: string; note_id: string | null; cards: number; due: number }
export interface Card { deck_id: string; card_id: string; question: string; answer: string; topic: string; due_at: string | null; interval_days: number | null; reps: number | null; last_grade: number | null }
export interface StudyRow { session_id: string; kind: string; started_at: string; ended_at: string | null; minutes: number | null; course_code: string | null; topic: string; note: string; source_ref: string | null }
export interface StudySummary { period: string; since: string | null; minutes: number; buckets: { key: string; minutes: number }[]; by_course: { course_code: string; minutes: number }[]; streak_days: number; days_studied: number }
export interface AssignmentRow {
  assignment_id: string; kind: "assignment" | "quiz" | "project"; title: string; course_code: string | null; skill_id: string | null;
  status: string; due_at: string | null; created_by: "student" | "agent" | "admin"; quiz_format: string | null;
  quiz_session_id: string | null; score: number | null; description: string; deliverables: { name: string; done: boolean }[];
  completed_at: string | null; created_at: string; updated_at: string; version: number;
  /** notes_quiz: set on a quiz written from the student's notes (a list gives only its size). */
  extra?: { topic?: string; notes_quiz?: { count: number; notes: string[]; attempts: number } } | null;
}

export async function studyOverview(sid: string, period = "week") {
  const [summary, list] = await Promise.all([
    wb<StudySummary>(sid, "GET", "/study/summary", undefined, { period }),
    wb<{ sessions: StudyRow[]; running: StudyRow | null }>(sid, "GET", "/study", undefined, { limit: 30 }),
  ]);
  return { summary, sessions: list.sessions.filter((s) => s.ended_at), running: list.running };
}
