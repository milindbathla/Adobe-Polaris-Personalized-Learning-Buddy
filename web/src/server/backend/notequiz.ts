/** Practice quizzes written from the student's own notes (workbook service). They sit on the Quizzes tab as added
 *  quizzes ("a-<assignment_id>"). The service holds the answers and grades each attempt; the assessment engine is not
 *  involved, so mastery and the plan do not move. */
import type { QuizAttempt, QuizResult as SubmitResult } from "@/features/quiz/types";
import type { QuizResult } from "@/features/workbook/types";
import { wb } from "./workbook";

interface Attempt {
  at: string; seconds: number; score: number;
  review: { n: number; question: string; given: string; answer: string; correct: boolean; explanation: string }[];
}
export interface NoteQuiz {
  assignment_id: string; title: string; notes: string[];
  questions: { question: string; options: string[] }[];
  attempts: Attempt[];
}

const SECONDS_PER_QUESTION = 90;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dm = (iso: string) => { const d = new Date(iso); return `${d.getDate()} ${MONTHS[d.getMonth()]}`; };
const outOfTen = (fraction: number) => Math.round(fraction * 100) / 10;
const path = (assignmentId: string) => `/note-quizzes/${encodeURIComponent(assignmentId)}`;

export const noteQuiz = (sid: string, assignmentId: string) => wb<NoteQuiz>(sid, "GET", path(assignmentId));

/** The quiz screen's shape, without any answer. */
export function noteAttempt(quiz: NoteQuiz, token: string): QuizAttempt {
  return {
    id: token, title: quiz.title, difficulty: "Practice from your notes",
    secondsLeft: quiz.questions.length * SECONDS_PER_QUESTION, current: 0, answers: {}, flags: [],
    questions: quiz.questions.map((q) => ({ kind: "Concept", format: "mcq", text: q.question, options: q.options, hint: "No hint is written for this question." })),
  };
}

export async function submitNoteAttempt(sid: string, assignmentId: string, body: { answers: Record<string, unknown>; seconds: number; flagged: number; hints: number; key: string }): Promise<SubmitResult> {
  const r = await wb<Attempt & { total: number }>(sid, "POST", `${path(assignmentId)}/answers`,
    { answers: body.answers, seconds: body.seconds, idem_key: body.key });
  return {
    total: r.total, answered: r.review.length, flagged: body.flagged, hintsUsed: body.hints, score: Math.round(r.score * 100),
    questions: r.review.map((q) => ({
      n: q.n, text: q.question, format: "mcq", correct: q.correct, score: q.correct ? 100 : 0,
      given: q.given, answer: q.answer, explanation: q.explanation, misconception: null,
    })),
  };
}

/** The latest attempt, in the result panel's shape; the trend is this quiz's own attempts. */
export function noteResult(quizId: string, quiz: NoteQuiz): QuizResult | null {
  const last = quiz.attempts.at(-1);
  if (!last) return null;
  const score = outOfTen(last.score);
  const accuracy = Math.round(last.score * 100);
  const shown = quiz.attempts.slice(-6);
  return {
    score, classAverage: null,
    firstAttemptDelta: quiz.attempts.length > 1 ? Math.round((score - outOfTen(quiz.attempts[0].score)) * 10) / 10 : null,
    accuracy, timeTaken: `${Math.floor(last.seconds / 60)}m ${last.seconds % 60}s`, rank: null,
    parts: [{ name: "Your notes", mine: accuracy, class: null }],
    // the time spent on each question is not recorded
    questions: last.review.map((q) => ({ n: q.n + 1, title: q.question, correct: q.correct, feedback: q.explanation || null, given: q.given, answer: q.answer })),
    trend: shown.map((a, i) => ({ quizId: i === shown.length - 1 ? quizId : `${quizId}#${a.at}`, label: dm(a.at), mine: outOfTen(a.score), class: null })),
    tip: null,
  };
}
