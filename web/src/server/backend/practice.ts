/**
 * D79: practice sets, the quizzes the planner suggests, and the monthly capstone project.
 *  - A practice set is sampled from the course's question bank; it never counts towards mastery.
 *  - A suggested quiz, once accepted with a date, is a quiz on the Quizzes tab (added by Buddy) and a fixed test on
 *    the calendar, so the next weekly plan works around it. Taking it counts towards mastery as any quiz does.
 *  - The capstone is an assignment of kind "project" that runs for a month; the student checks in on it.
 */
import { BackendError, gateway } from "./client";
import { id, wb } from "./workbook";

const enc = encodeURIComponent;
const COURSE = /^[A-Z]{2,5}\d{3}[A-Z]?$/;
const SKILL = /^(sk|nc|cs)_[a-z0-9_]{1,60}$/;

export interface PracticeQuestion {
  seq: number; type: string; grading: "auto" | "self"; question: string; options: unknown[]; difficulty: number | null;
  your_answer: string | null; result: "correct" | "partial" | "wrong" | "skipped" | null; answer: string | null;
  solution: string | null; needs_self_grade: boolean;
}
export interface PracticeSet { set_id: string; course_code: string; started_at: string; questions: PracticeQuestion[]; answered: number; total: number }
export interface PracticeSummary { set_id: string; course_code: string; started_at: string; last_answer_at: string | null; total: number; answered: number; done?: number; share_correct: number | null; seconds: number }

export const course = (v: unknown) => {
  if (typeof v !== "string" || !COURSE.test(v)) throw new BackendError(422, "INVALID_ARGUMENTS", "courseCode is invalid");
  return v;
};

export const listPractice = (sid: string, courseCode?: string) =>
  wb<{ sets: PracticeSummary[] }>(sid, "GET", "/practice", undefined, { course_code: courseCode, limit: 30 });
export const startPractice = (sid: string, courseCode: string, key?: string, blockEventId?: string) =>
  wb<PracticeSet>(sid, "POST", "/practice", { course_code: course(courseCode), idem_key: key, block_event_id: blockEventId });
export const getPractice = (sid: string, setId: string) => wb<PracticeSet>(sid, "GET", `/practice/${enc(id(setId, "setId"))}`);
export const answerPractice = (sid: string, setId: string, body: { seq: number; answer?: string; result?: string; seconds?: number }) =>
  wb<PracticeQuestion>(sid, "POST", `/practice/${enc(id(setId, "setId"))}/answer`, body);
export const finishPractice = (sid: string, setId: string) =>
  wb<{ answered: number; total: number; share_correct: number | null; minutes: number }>(sid, "POST", `/practice/${enc(id(setId, "setId"))}/finish`, {});

/** The courses a practice set can be opened for: this term's and backlogs (the planner's record). */
export async function practiceCourses(sid: string) {
  const r = await gateway<{ current: { code: string }[] }>("GET", `/recommendation/students/${enc(sid)}/record`).catch(() => ({ current: [] }));
  return r.current.map((c) => c.code);
}

// ---------------------------------------------------------------- suggested quizzes
export interface QuizSuggestion {
  course_code: string; skill_id: string; topic_id: string | null; topic: string | null; title: string; reason: string;
  suggest_by: string;
}

export async function quizSuggestions(sid: string): Promise<QuizSuggestion[]> {
  const r = await gateway<{ plan?: { quiz_suggestions?: QuizSuggestion[] } | null }>(
    "GET", `/recommendation/students/${enc(sid)}/plan`).catch(() => null);
  return r?.plan?.quiz_suggestions ?? [];
}

/** Accept a suggestion for a date: the quiz (added by Buddy) and its fixed calendar test. */
export async function acceptSuggestion(sid: string, b: { courseCode: unknown; skillId: unknown; topic?: unknown; title?: unknown; start: string; minutes?: unknown; key?: string }) {
  const code = course(b.courseCode);
  const skill = typeof b.skillId === "string" && SKILL.test(b.skillId) ? b.skillId : undefined;
  const minutes = Math.max(10, Math.min(Number(b.minutes) || 30, 120));
  const title = (typeof b.title === "string" && b.title.trim() ? b.title.trim() : `Quiz: ${code}`).slice(0, 200);
  const topic = typeof b.topic === "string" ? b.topic.trim().slice(0, 300) : "";
  const start = new Date(b.start);
  if (Number.isNaN(start.getTime()) || start.getTime() < Date.now() - 60_000) throw new BackendError(422, "INVALID_ARGUMENTS", "Pick a time that has not passed.");
  const end = new Date(start.getTime() + minutes * 60_000).toISOString();
  const a = await gateway<{ assignment_id: string }>("POST", `/workbook/students/${enc(sid)}/assignments`, {
    kind: "quiz", title, course_code: code, skill_id: skill, quiz_format: "mixed", topic: topic || undefined,
    due_at: b.start, actor: "agent", idem_key: b.key,
  });
  // a fixed test the planner works around; created by the agent, so it shows in Buddy's test colour. SOFT, not HARD:
  // the calendar never lets anyone move or cancel an agent-made HARD event, and the student must be able to
  // reschedule the quiz they accepted (a SOFT busy event is still kept free by the planner)
  await gateway("POST", `/calendar/students/${enc(sid)}/events`, {
    event_id: `evt_quiz_${a.assignment_id}`.slice(0, 80), type: "ASSESSMENT", subtype: "QUIZ", title, start: b.start, end,
    lock: "SOFT", links: { course_code: code, skill_ids: skill ? [skill] : [] },
  }).catch((e) => {
    if (!(e instanceof BackendError && /exists/i.test(e.message))) throw e; // a retried accept keeps the first event
  });
  return { quizId: `a-${a.assignment_id}`, assignmentId: a.assignment_id };
}

// ---------------------------------------------------------------- capstone
export interface Capstone {
  assignment_id: string; title: string; status: string; due_at: string | null; description: string; created_at: string;
  deliverables: { name: string; done: boolean }[];
  extra?: { month?: string; milestones?: string[]; skills?: string[]; checkins?: { at: string; note: string; progress: number | null }[] } | null;
}

export async function capstones(sid: string) {
  const r = await wb<{ assignments: Capstone[] }>(sid, "GET", "/assignments", undefined, { kind: "project", limit: 24 });
  return r.assignments;
}

/** The running project, written (LLM) when none runs; last month's moves to completed. */
export const ensureCapstone = (sid: string) =>
  gateway<{ project: Capstone | null; created: boolean; note?: string }>("POST", `/workbook/students/${enc(sid)}/capstone`, { actor: "agent" }, { timeoutMs: 120_000 });

export const checkinCapstone = (sid: string, assignmentId: string, note: string, progress?: number) =>
  wb(sid, "POST", `/capstone/${enc(id(assignmentId, "assignmentId"))}/checkin`, { note, progress });
