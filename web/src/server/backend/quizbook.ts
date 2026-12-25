/**
 * Quizzes in the original screens' shapes (WORK-018..024, QUIZ-001..010, ROAD-021).
 *
 * The original quiz page shows every question at once and grades on Submit; the assessment engine serves one item at
 * a time. The adapter bridges the two without changing either side:
 *   - GET  attempt: the validated questions for the quiz's scope (a course, a skill, or a past session to retake),
 *     with a signed attempt token that remembers which questions were shown and when;
 *   - POST attempt: opens a fixed-order session over the ANSWERED questions only, replays each answer in order
 *     (next -> submit), finishes, and hands the evidence to the planner. Unanswered questions are not evidence.
 * When a scope has no validated questions yet, a generation job is started (it needs the LLM) and the screen is told
 * to retry shortly.
 *
 * Quiz ids: "c-<COURSE>" (a quiz for a course), "s-<skill_id>" (a quiz for a skill), "sess-..." (a taken quiz),
 * "a-<assignment_id>" (a quiz the buddy or the student added to the Quizzes tab, with its format: mcq, numeric, code
 * or mixed; one written from notes is handled by notequiz.ts). Code answers are graded by the assessment engine against the item's unit tests in the local sandbox.
 */
import { createHmac, timingSafeEqual } from "node:crypto";
import { CODE_LANGUAGES, type CodeLanguage, type QuizAttempt, type QuizResult as SubmitResult } from "@/features/quiz/types";
import type { QuizResult, QuizzesData, TakenQuiz, TodoQuiz } from "@/features/workbook/types";
import type { Course } from "@/types/core";
import { catalogue, readableSkill } from "./catalogue";
import { BackendError, gateway } from "./client";
import { backendConfig } from "./config";
import { practiceCourses } from "./practice";
import { currentPlan } from "./profile";
import { noteAttempt, noteQuiz, noteResult, submitNoteAttempt } from "./notequiz";
import { courseQuizSkill, deliver, ENGINE_FORMATS, startJob, type CourseSkills, type QuizFormat, codeRuns } from "./quiz";
import { termAt, weekOf } from "./term";
import { wb, type AssignmentRow } from "./workbook";

const A = (sid: string) => `/assessment/students/${encodeURIComponent(sid)}`;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dm = (iso: string) => { const d = new Date(iso); return `${d.getDate()} ${MONTHS[d.getMonth()]}`; };
const MAX_QUESTIONS = 10;

interface ItemRow { item_id: string; format: string; skill: string; course_code: string; bloom_level: number; expected_time_s: number; topic: string }
interface StudentItem {
  item_id: string; format: string; stem: string; skill: string; bloom_level: number; topic: string; course_code: string;
  expected_time_s: number; options: { option_id: string; text: string }[]; n_hints: number; answer_unit?: string;
  sample_tests?: { input: unknown; expected: unknown }[]; starters?: Partial<Record<CodeLanguage, string>>;
}
interface StoredAttempt { seq: number; item_id: string; score: number; response_time_s?: number | null; rapid_guess?: boolean;
  feedback?: { explanation?: string } | null; misconception?: string | null;
  option_chosen?: string | null; answer_raw?: string | null }
interface StoredSession {
  session_id: string; status: string; skill: string; created_at?: string; finished_at?: string | null;
  attempts: StoredAttempt[]; remaining?: string[]; served?: string[]; result?: { items_served?: number; actual_score?: number } | null;
}
interface SessionRow { session_id: string; status: string; created_at: string; items_served: number }

/** Explanations carry grounding tags such as "[course:CHE212]" that mean nothing to the student. */
const plain = (text: string) => text.replace(/\s*\[course:[^\]]*\]/gi, "").trim();

/* ------------------------------------------------------------------ scope */

type Scope = ({ kind: "course"; code: string } | { kind: "skill"; skill: string } | { kind: "session"; sessionId: string }
  | { kind: "assignment"; assignmentId: string; code?: string; skill?: string; title: string; topic?: string }
  | { kind: "notes"; assignmentId: string; count: number }) & { format?: QuizFormat };

async function scopeOf(sid: string, quizId: string): Promise<Scope> {
  if (/^c-[A-Z0-9]{2,16}$/.test(quizId)) return { kind: "course", code: quizId.slice(2) };
  if (/^s-[a-z0-9_]{2,64}$/.test(quizId)) return { kind: "skill", skill: quizId.slice(2) };
  // a teach-back on one course: open questions written by the assessment engine (format short_text)
  if (/^t-[A-Z0-9]{2,16}$/.test(quizId)) return { kind: "course", code: quizId.slice(2), format: "teachback" };
  if (/^sess-[a-z0-9]{6,40}$/.test(quizId)) return { kind: "session", sessionId: quizId };
  if (/^a-[A-Za-z0-9_]{6,60}$/.test(quizId)) {
    const id = quizId.slice(2);
    const a = (await wb<{ assignments: AssignmentRow[] }>(sid, "GET", "/assignments", undefined, { kind: "quiz", limit: 500 }))
      .assignments.find((x) => x.assignment_id === id);
    if (a?.extra?.notes_quiz) return { kind: "notes", assignmentId: id, count: a.extra.notes_quiz.count };
    if (!a || !(a.course_code || a.skill_id)) throw new BackendError(404, "NOT_FOUND", "No such quiz.");
    return { kind: "assignment", assignmentId: id, code: a.course_code ?? undefined, skill: a.skill_id ?? undefined,
      title: a.title, topic: a.extra?.topic || undefined, format: (a.quiz_format as QuizFormat | null) ?? "mcq" };
  }
  throw new BackendError(404, "NOT_FOUND", "No such quiz.");
}

/** The course / skill a (non-session) scope draws questions from. */
type Target = { kind: "course"; code: string } | { kind: "skill"; skill: string };
function target(s: Exclude<Scope, { kind: "session" | "notes" }>): Target {
  if (s.kind === "assignment") return s.skill ? { kind: "skill", skill: s.skill } : { kind: "course", code: s.code! };
  return s.kind === "skill" ? { kind: "skill", skill: s.skill } : { kind: "course", code: s.code };
}

/** The skill a course quiz practises: the plan's gap skill for it, else the first skill the assessment KB maps. */
async function courseSkill(sid: string, code: string, format?: QuizFormat): Promise<string | null> {
  const plan = await currentPlan(sid).catch(() => null);
  const placed = plan?.plan.semester_plan.terms.flatMap((t) => t.courses).find((c) => c.code === code);
  const record = await gateway<CourseSkills>("GET", `/assessment/courses/${encodeURIComponent(code)}`).catch(() => null);
  return courseQuizSkill(record, placed?.reason_trace?.gap_skill, format) ?? null;
}

async function session(sid: string, sessionId: string) {
  return gateway<StoredSession>("GET", `${A(sid)}/sessions/${encodeURIComponent(sessionId)}`).catch((e) => {
    if (e instanceof BackendError && (e.status === 404 || e.status === 422)) throw new BackendError(404, "NOT_FOUND", "No such quiz.");
    throw e;
  });
}

/** Validated questions for a scope, in the formats it asks for (multiple choice unless a quiz says otherwise). */
async function scopeItems(sid: string, scope: Scope): Promise<string[]> {
  if (scope.kind === "notes") return [];  // its questions are kept with the notes quiz, not in the item bank
  if (scope.kind === "session") {
    const s = await session(sid, scope.sessionId);
    return [...new Set([...s.attempts.map((a) => a.item_id), ...(s.served ?? []), ...(s.remaining ?? [])])].slice(0, MAX_QUESTIONS);
  }
  const t = target(scope);
  const skill = t.kind === "skill" ? t.skill : await courseSkill(sid, t.code, scope.format);
  if (!skill) throw new BackendError(422, "NO_SKILL_MAPPING", "This course has no skill mapped in the knowledge base yet, so a quiz can't be built for it.");
  const course = t.kind === "course" ? t.code : null;
  const wanted = new Set<string>(ENGINE_FORMATS[scope.format ?? "mcq"]);
  // a quiz on one syllabus topic uses only questions written on that topic (others are about something else)
  const topic = scope.kind === "assignment" ? scope.topic : undefined;
  const list = (query: Record<string, string>) =>
    gateway<{ items: (ItemRow & { student_id?: string | null })[] }>("GET", "/assessment/items", undefined,
      { query: { status: "validated", skill, ...query } }).then((r) => r.items);
  // A topic quiz may use any checked question on its topic, as the planner counts them (agent_gateway/quiz_tools.py):
  // with own questions only, a topic the bank can't write on had none to give. The quiz keeps the LAST questions of
  // this list (slice(-MAX_QUESTIONS) below), so the student's own go at the end, where they are kept first.
  const items = topic
    ? (await list({ topic, limit: "1000" })).sort((a, b) => Number(a.student_id === sid) - Number(b.student_id === sid))
    : await list({ student_id: sid, limit: "200" });
  const rows = items.filter((i) => wanted.has(i.format));
  const preferred = course ? [...rows.filter((i) => i.course_code === course), ...rows.filter((i) => i.course_code !== course)] : rows;
  return preferred.slice(-MAX_QUESTIONS).map((i) => i.item_id);
}

/** The last generation job this server process started for each quiz. It is kept after the job ends, so a job that
 *  wrote nothing is never followed by another (paid) one unless the student asks to try again. */
const generating = new Map<string, { jobId: string; at: number }>();

/** That job as the engine has it now; null when none was started. A job older than 15 minutes counts as ended. */
async function lastJob(sid: string, quizId: string) {
  const started = generating.get(`${sid}:${quizId}`);
  if (!started) return null;
  const job = await gateway<{ status: string; n_slots: number; done_slots?: number; validated_item_ids: string[]; failed_slots?: unknown[]; slot_stages?: Record<string, string> }>("GET", `/assessment/jobs/${encodeURIComponent(started.jobId)}`);
  // Once every question is written and checked the job only calibrates difficulty (more model calls, up to a
  // minute): the questions are already saved, so the quiz need not wait for that.
  const writing = (job.done_slots ?? 0) < job.n_slots;
  const running = (job.status === "queued" || job.status === "running") && writing && Date.now() - started.at <= 15 * 60_000;
  const checking = Object.values(job.slot_stages ?? {}).filter((s) => s === "checking").length;
  // "of m" drops slots that already failed checks, so the count ends at the number of questions the quiz really
  // gets (to-do board: it said "of 5" and then gave 1, 3 or 4).
  const total = Math.max(job.validated_item_ids.length, job.n_slots - (job.failed_slots?.length ?? 0), 1);
  return { ...job, running, total, checking };
}

/** A running generation job for this quiz, with how far it has got; null when none is running. */
async function runningJob(sid: string, quizId: string) {
  const job = await lastJob(sid, quizId).catch(() => null);
  return job?.running ? job : null;
}

/** Starts a job for a quiz that has had none; `again` (the student's "Try again") also after one that ended. */
async function generate(sid: string, quizId: string, scope: Scope, again = false) {
  const key = `${sid}:${quizId}`;
  if (generating.has(key) && (!again || await runningJob(sid, quizId))) return;
  if (scope.kind === "session" || scope.kind === "notes") return;  // the questions exist; nothing to write
  const t = target(scope);
  const picked = scope.kind === "assignment" && scope.topic && scope.code && scope.skill
    ? { courseCode: scope.code, skillId: scope.skill, topic: scope.topic } : null;
  const count = scope.format === "teachback" ? 3 : 5;  // spoken explanations take longer than a choice
  const job = await startJob(sid, picked ? { ...picked, count, format: scope.format }
    : t.kind === "course" ? { courseCode: t.code, count, format: scope.format }
    : { skillId: t.skill, count, format: scope.format });
  generating.set(key, { jobId: job.jobId, at: Date.now() });
}

/**
 * Whether a quiz's questions are ready, and (with `start`) start writing them now, as a background job in the
 * assessment engine, so the quiz is usually ready by the time the student opens it. Nothing here waits for the model.
 * "failed": the job ended with no usable question; only `again` starts another.
 */
export async function quizStatus(sid: string, quizId: string, start = false, again = false): Promise<{ state: "ready" | "preparing" | "idle" | "failed"; ready: number; total: number; checking?: number }> {
  const scope = await scopeOf(sid, quizId);
  if (scope.kind === "notes") return { state: "ready", ready: scope.count, total: scope.count };
  const ids = await scopeItems(sid, scope).catch(() => [] as string[]);
  let job = await runningJob(sid, quizId);
  // not while more are being written: the student sees the count reach the last one and gets the whole quiz
  if (ids.length && !job) return { state: "ready", ready: ids.length, total: ids.length };
  if (!job && (start || again) && scope.kind !== "session") {
    await generate(sid, quizId, scope, again);
    job = await runningJob(sid, quizId);
  }
  if (job) return { state: "preparing", ready: job.validated_item_ids.length, total: job.total, checking: job.checking };
  const ended = !ids.length && (await lastJob(sid, quizId).catch(() => null))?.running === false;
  return { state: ended ? "failed" : "idle", ready: ids.length, total: 0 };
}

/* ------------------------------------------------------------------ attempt token */

/** `n`: a notes quiz, whose questions are not items. */
interface Token { q: string; i: string[]; t: number; n?: 1 }

const sign = (body: string) => createHmac("sha256", backendConfig.sessionSecret).update(`quiz:${body}`).digest("base64url");

function encodeToken(t: Token) {
  const body = Buffer.from(JSON.stringify(t)).toString("base64url");
  return `${body}.${sign(body)}`;
}

function decodeToken(value: string): Token {
  const [body, mac] = value.split(".");
  const good = body && mac && mac.length === sign(body).length && timingSafeEqual(Buffer.from(mac), Buffer.from(sign(body)));
  if (!good) throw new BackendError(404, "NOT_FOUND", "No such quiz attempt.");
  return JSON.parse(Buffer.from(body, "base64url").toString()) as Token;
}

/* ------------------------------------------------------------------ the quiz page */

const KIND: Record<string, "Concept" | "Calculation" | "Proof" | "Coding"> = { mcq_4: "Concept", numeric: "Calculation", staged: "Proof", code: "Coding" };
const FORMAT: Record<string, "mcq" | "numeric" | "code"> = { mcq_4: "mcq", numeric: "numeric", code: "code" };

/** A starting point for a code question: the function named in its stem ("Write `f(a, b)` ..."). */
function starter(stem: string) {
  // the full signature from a code block in the stem first (type hints and return type included)
  const full = /def\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(->\s*[^:\n`]+)?:/.exec(stem);
  if (full) return `def ${full[1]}(${full[2].trim()})${full[3] ? ` ${full[3].trim()}` : ""}:\n    # your code here\n    pass\n`;
  const m = /`([A-Za-z_]\w*)\(([^)`]*)\)`/.exec(stem) ?? /def\s+([A-Za-z_]\w*)\s*\(([^)]*)\)/.exec(stem);
  return m ? `def ${m[1]}(${m[2]}):\n    # your code here\n    pass\n` : "def solution():\n    # your code here\n    pass\n";
}
const LEVEL = (bloom: number) => (bloom <= 2 ? "Easy" : bloom === 3 ? "Medium" : "Hard");

async function titleFor(sid: string, scope: Scope) {
  const cat = await catalogue();
  if (scope.kind === "course") return `${scope.code} · ${cat.courses.get(scope.code)?.title ?? "Practice"}`;
  if (scope.kind === "skill") return `Practice · ${cat.skills.get(scope.skill)?.name ?? readableSkill(scope.skill)}`;
  if (scope.kind === "assignment") return scope.title;
  if (scope.kind === "notes") return "Quiz from your notes";
  const s = await session(sid, scope.sessionId);
  return `Retake · ${cat.skills.get(s.skill)?.name ?? readableSkill(s.skill)}`;
}

/** QUIZ-001: every question of the quiz, in the original screen's shape. */
/** The quiz's validated questions, starting the job that writes them when there are none; throws while they are
 *  being written (503, retryable) or when the job wrote none (409). */
async function readyItems(sid: string, quizId: string, scope: Scope): Promise<string[]> {
  let ids = await scopeItems(sid, scope);
  // undefined: the job could not be read just now, so keep waiting rather than guess that it ended
  const job = await lastJob(sid, quizId).catch(() => undefined);
  if (!ids.length) {
    if (!generating.has(`${sid}:${quizId}`)) await generate(sid, quizId, scope);
    else if (job && !job.running) {
      ids = await scopeItems(sid, scope);  // it may have saved its questions since the first read
      // 409, not retryable: the page stops asking and offers "Try again"
      if (!ids.length) throw new BackendError(409, "QUESTIONS_FAILED", "Polaris couldn’t write any usable questions for this quiz this time.");
    }
  }
  if (!ids.length || job?.running) {
    const progress = job?.running ? ` ${job.validated_item_ids.length} of ${job.total} questions are ready.` : "";
    throw new BackendError(503, "QUESTIONS_GENERATING", `Polaris is writing and checking the questions for this quiz.${progress}`, true);
  }
  return ids;
}

export async function attemptView(sid: string, quizId: string): Promise<QuizAttempt> {
  const scope = await scopeOf(sid, quizId);
  if (scope.kind === "notes") return noteAttempt(await noteQuiz(sid, scope.assignmentId), encodeToken({ q: quizId, i: [], t: Date.now(), n: 1 }));
  const ids = await readyItems(sid, quizId, scope);
  // The student view has no hint text; the full record is read here (server-side only) and only the first hint kept.
  const items = await Promise.all(ids.map(async (id) => {
    const [view, full] = await Promise.all([
      gateway<{ item: StudentItem }>("GET", `/assessment/items/${encodeURIComponent(id)}`),
      gateway<{ item: { hints?: (string | { text?: string })[] } }>("GET", `/assessment/items/${encodeURIComponent(id)}`, undefined, { query: { include_key: "true" } }).catch(() => null),
    ]);
    const first = full?.item.hints?.[0];
    return { ...view.item, hint: typeof first === "string" ? first : first?.text ?? "" };
  }));
  // multiple choice with options, numbers, and code (when this server runs it); other formats (staged, open answers) are not shown here
  const runs = items.some((i) => i.format === "code") && await codeRuns();
  const shown = items.filter((i) => (i.format === "mcq_4" && i.options.length > 0) || i.format === "numeric" || (i.format === "code" && runs));
  const bloom = Math.round(shown.reduce((a, i) => a + i.bloom_level, 0) / Math.max(1, shown.length));
  return {
    id: encodeToken({ q: quizId, i: shown.map((i) => i.item_id), t: Date.now() }),
    title: await titleFor(sid, scope),
    difficulty: LEVEL(bloom),
    secondsLeft: Math.max(120, shown.reduce((a, i) => a + (i.expected_time_s || 60), 0)),
    current: 0,
    answers: {},
    flags: [],
    questions: shown.map((i) => ({
      kind: KIND[i.format] ?? "Concept",
      format: FORMAT[i.format] ?? "mcq",
      text: i.stem,
      options: i.options.map((o) => o.text),
      hint: i.hint || "No hint is written for this question.",
      ...(i.format === "numeric" && i.answer_unit ? { unit: i.answer_unit } : {}),
      ...(i.format === "code" ? { starter: starter(i.stem), starters: { python: starter(i.stem), ...i.starters }, samples: (i.sample_tests ?? []).map(sample) } : {}),
    })),
  };
}

/** A sample test as the student reads it: the call's arguments and the value it should return. */
const show = (v: unknown) => JSON.stringify(v) ?? "None";
function sample(t: { input: unknown; expected: unknown }) {
  const args = Array.isArray(t.input) ? t.input : [t.input];
  return { input: args.map(show).join(", "), expected: show(t.expected) };
}

/** Run the student's code for one question against its visible sample tests only. Nothing is graded or stored. */
export async function runSamples(token: string, body: { index?: unknown; code?: unknown; language?: unknown }) {
  const t = decodeToken(token);
  const index = Number(body.index);
  const code = typeof body.code === "string" ? body.code.slice(0, 20_000) : "";
  const itemId = Number.isInteger(index) ? t.i[index] : undefined;
  if (!itemId) throw new BackendError(400, "INVALID_REQUEST", "No such question.");
  if (!code.trim()) throw new BackendError(400, "INVALID_REQUEST", "Write some code first.");
  const out = await gateway<{ results: { input: unknown; expected: unknown; output: unknown; error: string | null; passed: boolean }[]; passed: number; total: number; hidden: number; error?: string | null }>(
    "POST", `/assessment/items/${encodeURIComponent(itemId)}/run`, { code, language: CODE_LANGUAGES.find((l) => l === body.language) ?? "python" });
  return {
    passed: out.passed, total: out.total, hidden: out.hidden, error: out.error ?? null,
    // a program that did not compile or run has the same message on every row: show it once, below the table
    results: out.results.map((r) => ({ ...sample(r), output: out.error ? "—" : r.error ? `${r.error} raised` : show(r.output), passed: r.passed })),
  };
}

/** QUIZ-008/009: grade the answered questions through a real session, then send the evidence to the planner. */
export async function submitAttempt(sid: string, token: string, body: { answers?: unknown; flags?: unknown; hints?: unknown; languages?: unknown }): Promise<SubmitResult> {
  const t = decodeToken(token);
  const answers = (body.answers && typeof body.answers === "object" ? body.answers : {}) as Record<string, unknown>;
  const flags = Array.isArray(body.flags) ? body.flags.filter((x) => Number.isInteger(x)) as number[] : [];
  const languages = (body.languages && typeof body.languages === "object" ? body.languages : {}) as Record<string, unknown>;
  const hints = new Set(Array.isArray(body.hints) ? body.hints.filter((x) => Number.isInteger(x)) as number[] : []);
  if (t.n) {
    const id = t.q.slice(2);
    // one attempt per started quiz: a repeated submit returns the first grading
    return submitNoteAttempt(sid, id, { answers, seconds: (Date.now() - t.t) / 1000, flagged: flags.length, hints: hints.size, key: `nq.${id}.${t.t}` });
  }
  // an option index (multiple choice) or text (a number, or code); empty text is not an answer
  const answered = Object.entries(answers)
    .map(([k, v]) => [Number(k), v] as const)
    .filter(([k, v]) => Number.isInteger(k) && k >= 0 && k < t.i.length &&
      ((typeof v === "number" && Number.isInteger(v) && v >= 0 && v < 8) || (typeof v === "string" && v.trim().length > 0 && v.length <= 20000)))
    .sort((a, b) => a[0] - b[0]);
  const out = { total: t.i.length, answered: answered.length, flagged: flags.length, hintsUsed: hints.size };
  if (!answered.length) return out;

  // The original screen does not time each question; the time on the quiz is shared evenly across answers.
  const perItem = Math.max(1, Math.min(7200, (Date.now() - t.t) / 1000 / answered.length));
  const ids = answered.map(([k]) => t.i[k]);
  const s = await gateway<{ session_id: string }>("POST", `${A(sid)}/sessions`, {
    assessment_type: "quiz", item_ids: ids, serve: "fixed", min_items: ids.length, max_items: ids.length,
  });
  const base = `${A(sid)}/sessions/${encodeURIComponent(s.session_id)}`;
  const codeResults: NonNullable<SubmitResult["codeResults"]> = [];
  const review: NonNullable<SubmitResult["questions"]> = [];
  const moved = new Map<string, { before: number; after: number }>();
  let points = 0;
  for (const [k, given] of answered) {
    const n = await gateway<{ done: boolean; item?: StudentItem }>("POST", `${base}/next`);
    if (n.done || !n.item) break;
    if (n.item.item_id !== t.i[k]) throw new BackendError(409, "ORDER_MISMATCH", "The quiz changed while you were answering. Open it again.");
    const common = { response_time_s: Math.round(perItem * 10) / 10, hints_requested: hints.has(k) ? 1 : 0 };
    let submission: Record<string, unknown>;
    if (n.item.format === "code") {
      if (typeof given !== "string") throw new BackendError(422, "INVALID_ARGUMENTS", `Question ${k + 1} needs code.`);
      const language = CODE_LANGUAGES.find((l) => l === languages[k]) ?? "python";
      submission = { ...common, code: given, language };  // run by the engine against the unit tests in the local sandbox
    } else if (n.item.format === "numeric") {
      const value = Number(String(given).trim());
      if (!Number.isFinite(value)) throw new BackendError(422, "INVALID_ARGUMENTS", `Question ${k + 1} needs a number.`);
      submission = { ...common, answer_value: value };
    } else {
      const opt = typeof given === "number" ? n.item.options[given] : undefined;
      if (!opt) throw new BackendError(422, "INVALID_ARGUMENTS", `Question ${k + 1} has no option ${Number(given) + 1}.`);
      submission = { ...common, option_chosen: opt.option_id };
    }
    const r = await gateway<{ score: number; tests?: { passed: number; total: number; error: string } | null;
      feedback?: { correct_answer?: unknown; explanation?: string }; misconception?: string | null;
      skill_updates?: Record<string, { "P(L)"?: [number, number] }> }>("POST", `${base}/attempts`, { item_id: n.item.item_id, submission });
    points += r.score ?? 0;
    // the review: what was given, the right answer (an option's text, a number, or "passes the tests"), and why
    const key = r.feedback?.correct_answer;
    const optionText = (id: unknown) => n.item!.options.find((o) => o.option_id === id)?.text ?? null;
    const answer = n.item.format === "mcq_4" ? optionText(key)
      : n.item.format === "numeric" ? (key && typeof key === "object" && "value" in key ? String((key as { value: unknown }).value) : key != null ? String(key) : null)
      : null;
    review.push({
      n: k, text: n.item.stem, format: n.item.format === "code" ? "code" : n.item.format === "numeric" ? "numeric" : "mcq",
      correct: (r.score ?? 0) >= 0.999, score: Math.round((r.score ?? 0) * 100),
      given: n.item.format === "mcq_4" ? optionText((submission as { option_chosen?: string }).option_chosen) ?? "" : n.item.format === "code" ? "Your code" : String(given),
      answer: n.item.format === "code" ? null : answer, explanation: plain(r.feedback?.explanation ?? ""), misconception: r.misconception || null,
    });
    // mastery per skill: the first value before this quiz and the last after it
    for (const [skill, u] of Object.entries(r.skill_updates ?? {})) {
      const pl = u["P(L)"];
      if (!pl) continue;
      const m = moved.get(skill);
      moved.set(skill, { before: m?.before ?? pl[0], after: pl[1] });
    }
    if (n.item.format === "code" && r.tests) {
      codeResults.push({ question: k, passed: r.tests.passed, total: r.tests.total, ...(r.tests.error ? { error: r.tests.error.slice(0, 120) } : {}) });
    }
  }
  await gateway("POST", `${base}/finish`);
  await deliver(sid, s.session_id);
  const score = Math.round((points / answered.length) * 100);
  // a quiz on the Quizzes tab is marked graded with its score and session
  if (t.q.startsWith("a-")) {
    await wb(sid, "POST", `/assignments/${encodeURIComponent(t.q.slice(2))}/status`,
      { status: "graded", score: score / 100, quiz_session_id: s.session_id }).catch(() => undefined);
  }
  const cat = await catalogue();
  const skills = [...moved].map(([id, m]) => ({ id, name: cat.skills.get(id)?.name ?? readableSkill(id),
    before: Math.round(m.before * 100), after: Math.round(m.after * 100) })).sort((a, b) => Math.abs(b.after - b.before) - Math.abs(a.after - a.before));
  return { ...out, score, questions: review, skills, ...(codeResults.length ? { codeResults } : {}) };
}

/* ------------------------------------------------------------------ workbook quizzes */

async function sessions(sid: string) {
  const r = await gateway<{ sessions?: SessionRow[] }>("GET", A(sid));
  return (r.sessions ?? []).filter((s) => s.status === "finished").sort((a, b) => a.created_at.localeCompare(b.created_at));
}

/** The course a taken quiz belongs to: the one its questions were written for, else the one that practises its skill. */
export async function courseOfSession(s: { skill?: string; attempts?: { item_id: string }[] }, current: string[], bySkill: Map<string, string>) {
  const item = s.attempts?.[0] && await gateway<{ item: StudentItem }>("GET", `/assessment/items/${encodeURIComponent(s.attempts[0].item_id)}`).catch(() => null);
  const code = item?.item.course_code;
  return code && current.includes(code) ? code : bySkill.get(s.skill ?? "") ?? "SKILLS";
}

/** WORK-018: quizzes for this term's courses (to take) and finished sessions (taken), by week and course. */
export async function quizzes(sid: string, now = new Date()): Promise<QuizzesData> {
  const [cat, plan, done, registered] = await Promise.all([catalogue(), currentPlan(sid).catch(() => null), sessions(sid), practiceCourses(sid)]);
  const terms = plan?.plan.semester_plan.terms ?? [];
  const current = terms.find((t) => t.courses.some((c) => c.reason_trace?.rule_ids?.includes("CURRENT_TERM_LOCK"))) ?? terms[0];
  const term = termAt(now);
  const thisWeek = Math.max(1, weekOf(now, term));
  // registered courses can be missing from the plan (as on the course page)
  const termCodes = [...new Set([...(current?.courses ?? []).slice(0, 5).map((c) => c.code), ...registered])];
  const courses: Course[] = termCodes.map((code) => {
    const name = cat.courses.get(code)?.title ?? code;
    return { code, name, shortName: name.split(" ").slice(0, 2).join(" ") };
  });

  // a course's quiz leaves "Upcoming" once one for that course was finished this week (it is under Taken)
  const weekStart = new Date(term.start.getTime() + (thisWeek - 1) * 7 * 86_400_000);
  const recent = await Promise.all(done.filter((s) => new Date(s.created_at) >= weekStart)
    .map((s) => session(sid, s.session_id).then((x) => x.skill).catch(() => null)));
  const practisedThisWeek = new Set(recent.filter(Boolean));
  const todo: TodoQuiz[] = [];
  for (const c of courses) {
    const skill = await courseSkill(sid, c.code);
    if (!skill || practisedThisWeek.has(skill)) continue;
    const ready = await scopeItems(sid, { kind: "course", code: c.code }).catch(() => []);
    const job = await runningJob(sid, `c-${c.code}`);
    const skillName = cat.skills.get(skill)?.name ?? readableSkill(skill);
    todo.push({
      id: `c-${c.code}`, status: "todo", courseCode: c.code, week: thisWeek, number: "Practice", topic: skillName,
      kind: "quiz", questionCount: ready.length || 5, minutes: Math.max(1, Math.round((ready.length || 5) * 1.5)), level: "Easy",
      availability: job ? `Preparing questions (${job.validated_item_ids.length} of ${job.total})` : ready.length ? "Ready now" : "Questions written when you open it",
      covers: [{ name: skillName, count: ready.length || 5 }],
      sources: [{ title: `${c.code} syllabus`, kind: "Reading", meta: "Course knowledge base" }],
    });
  }

  // A taken quiz sits under the course whose skill it practised, else under "Skills".
  const skillCourse = new Map<string, string>();
  for (const c of courses) { const s = await courseSkill(sid, c.code); if (s && !skillCourse.has(s)) skillCourse.set(s, c.code); }
  const stored = await Promise.all(done.slice(-20).map((s) => session(sid, s.session_id).catch(() => null)));
  const codes = await Promise.all(stored.map((s) => (s ? courseOfSession(s, courses.map((c) => c.code), skillCourse) : "SKILLS")));
  const taken: TakenQuiz[] = stored.flatMap((s, i) => {
    if (!s) return [];
    const served = s.result?.items_served ?? s.attempts.length;
    if (!served) return [];
    const code = codes[i];
    const week = weekOf(new Date(s.created_at ?? done[i].created_at), term);
    return [{
      id: s.session_id, status: "taken" as const, courseCode: code, week: Math.max(1, Math.min(thisWeek, week)), number: `Q${i + 1}`,
      topic: cat.skills.get(s.skill)?.name ?? readableSkill(s.skill), score: Math.round(((s.result?.actual_score ?? 0) / served) * 100) / 10,
      takenAt: dm(s.created_at ?? done[i].created_at),
    }];
  });
  // quizzes the buddy or the student added (student.assignment, kind quiz): to take, or graded with their session
  const added = await wb<{ assignments: AssignmentRow[] }>(sid, "GET", "/assignments", undefined, { kind: "quiz", limit: 100 })
    .catch(() => ({ assignments: [] as AssignmentRow[] }));
  let other = false; // an added quiz with no course of this term goes under "Skills"
  const FORMAT_NAME: Record<string, string> = { mcq: "Multiple choice", numeric: "Calculation", code: "Coding", mixed: "Mixed" };
  for (const a of added.assignments) {
    if (a.status === "cancelled") continue;
    const code = a.course_code && courses.some((c) => c.code === a.course_code) ? a.course_code : (other = true, "SKILLS");
    const when = new Date(a.due_at ?? a.created_at);
    const week = Math.max(1, Math.min(thisWeek, weekOf(when, term)));
    const by = a.created_by === "agent" ? "buddy" as const : "you" as const;
    const fromNotes = a.extra?.notes_quiz;
    if (fromNotes) {
      if (fromNotes.attempts) {
        const at = a.completed_at ?? a.updated_at;
        taken.push({ id: `a-${a.assignment_id}`, status: "taken", fromNotes: true, courseCode: code, week: Math.max(1, Math.min(thisWeek, weekOf(new Date(at), term))),
          number: "From your notes", topic: a.title, score: Math.round((a.score ?? 0) * 100) / 10, takenAt: dm(at) });
      } else {
        todo.push({ id: `a-${a.assignment_id}`, status: "todo", fromNotes: true, courseCode: code, week: thisWeek, number: "From your notes", topic: a.title,
          kind: "quiz", questionCount: fromNotes.count, minutes: Math.max(1, Math.round(fromNotes.count * 1.5)), level: "Easy", availability: "Ready now",
          covers: [{ name: "Multiple choice", count: fromNotes.count }],
          sources: fromNotes.notes.slice(0, 8).map((title) => ({ title, kind: "Reading" as const, meta: "Your note" })), addedBy: by, format: "mcq" });
      }
      continue;
    }
    if (a.status === "graded" && a.quiz_session_id) {
      const done = taken.find((q) => q.id === a.quiz_session_id);
      if (done) done.topic = a.title;
      else taken.push({ id: a.quiz_session_id, status: "taken", courseCode: code, week, number: by === "buddy" ? "From Polaris" : "Your quiz",
        topic: a.title, score: Math.round((a.score ?? 0) * 100) / 10, takenAt: dm(a.completed_at ?? a.updated_at) });
      continue;
    }
    const st = await quizStatus(sid, `a-${a.assignment_id}`).catch(() => null);
    // once the questions are written, say how many there really are
    const n = st?.state === "ready" ? st.ready : a.quiz_format === "code" ? 3 : 5;
    todo.push({
      id: `a-${a.assignment_id}`, status: "todo", courseCode: code, week: a.due_at ? Math.max(thisWeek, weekOf(when, term)) : thisWeek,
      number: by === "buddy" ? "From Polaris" : "Your quiz", topic: a.title, kind: "quiz", questionCount: n,
      minutes: a.quiz_format === "code" ? 30 : Math.round(n * 1.5), level: a.quiz_format === "code" ? "Medium" : "Easy",
      availability: !st ? "Ready soon" : st.state === "ready" ? (a.due_at ? `Ready · due ${dm(a.due_at)}` : "Ready now")
        : st.state === "preparing" ? `Preparing questions (${st.ready} of ${st.total})` : st.state === "failed" ? "Not written: open it to try again" : a.due_at ? `Due ${dm(a.due_at)}` : "Questions written when you open it",
      covers: [{ name: FORMAT_NAME[a.quiz_format ?? "mcq"] ?? "Questions", count: n }],
      sources: a.description ? [{ title: a.description.slice(0, 80), kind: "Reading", meta: by === "buddy" ? "Note from Polaris" : "Your note" }] : [],
      addedBy: by, format: a.quiz_format ?? "mcq", dueAt: a.due_at,
    });
  }
  if (other || taken.some((t) => t.courseCode === "SKILLS")) courses.push({ code: "SKILLS", name: "Skill quizzes", shortName: "Skills" });

  const weeksUsed = new Set([thisWeek, ...taken.map((q) => q.week), ...todo.map((q) => q.week)]);
  // only weeks that hold something (and this one), so a far-off date never pushes the others out
  const weeks = [...weeksUsed].sort((a, b) => a - b).map((n) => {
    const from = new Date(term.start.getTime() + (n - 1) * 7 * 86_400_000);
    const to = new Date(from.getTime() + 6 * 86_400_000);
    return { n, range: `${dm(from.toISOString())} to ${dm(to.toISOString())}`, current: n === thisWeek };
  });
  return { weeks, courses, quizzes: [...taken, ...todo] };
}

/** What a past attempt chose or typed, and the right answer (multiple choice and numbers; code has neither). */
function reviewAnswers(a: StoredAttempt, item: StudentItem | null, key: { options?: { text: string; correct?: boolean }[]; answer_key?: unknown } | null | undefined) {
  if (item?.format === "mcq_4") {
    return { given: item.options.find((o) => o.option_id === a.option_chosen)?.text ?? null, answer: key?.options?.find((o) => o.correct)?.text ?? null };
  }
  if (item?.format !== "numeric") return {};
  const k = key?.answer_key;
  return { given: a.answer_raw || null, answer: k && typeof k === "object" && "value" in k ? String((k as { value: unknown }).value) : typeof k === "number" || typeof k === "string" ? String(k) : null };
}

/** The result of a quiz written from notes: its latest attempt. */
export async function notesResult(sid: string, quizId: string): Promise<QuizResult> {
  const scope = await scopeOf(sid, quizId);
  const r = scope.kind === "notes" ? noteResult(quizId, await noteQuiz(sid, scope.assignmentId)) : null;
  if (!r) throw new BackendError(404, "NOT_FOUND", "No such quiz result.");
  return r;
}

/** WORK-022: a taken quiz's stored result. Class averages, ranks and first-attempt deltas have no source: null. */
export async function result(sid: string, sessionId: string): Promise<QuizResult> {
  const [s, cat, done] = await Promise.all([session(sid, sessionId), catalogue(), sessions(sid)]);
  const served = s.result?.items_served ?? s.attempts.length;
  const score = served ? Math.round(((s.result?.actual_score ?? 0) / served) * 100) / 10 : 0;
  const stems = await Promise.all(s.attempts.map((a) =>
    gateway<{ item: StudentItem }>("GET", `/assessment/items/${encodeURIComponent(a.item_id)}`).then((r) => r.item).catch(() => null)));
  // the right answers are read server-side only, for the questions this finished session already answered
  const keys = s.status === "finished" ? await Promise.all(s.attempts.map((a) =>
    gateway<{ item: { options?: { option_id: string; text: string; correct?: boolean }[]; answer_key?: unknown } }>(
      "GET", `/assessment/items/${encodeURIComponent(a.item_id)}`, undefined, { query: { include_key: "true" } }).then((r) => r.item).catch(() => null))) : [];
  const seconds = s.attempts.reduce((sum, a) => sum + (a.response_time_s ?? 0), 0);
  const byTopic = new Map<string, { right: number; n: number }>();
  s.attempts.forEach((a, i) => {
    const topic = stems[i]?.topic || "General";
    const t = byTopic.get(topic) ?? { right: 0, n: 0 };
    byTopic.set(topic, { right: t.right + a.score, n: t.n + 1 });
  });
  const same = (await Promise.all(done.filter((x) => x.session_id !== sessionId).slice(-5).map((x) => session(sid, x.session_id).catch(() => null))))
    .filter((x): x is StoredSession => Boolean(x && x.skill === s.skill));
  const trendOf = (x: StoredSession) => {
    const n = x.result?.items_served ?? x.attempts.length;
    return { quizId: x.session_id, label: dm(x.created_at ?? ""), mine: n ? Math.round(((x.result?.actual_score ?? 0) / n) * 100) / 10 : 0, class: null };
  };
  const misconception = s.attempts.find((a) => a.misconception)?.misconception;
  return {
    score,
    classAverage: null,
    firstAttemptDelta: same.length ? Math.round((score - trendOf(same[0]).mine) * 10) / 10 : null,
    accuracy: served ? Math.round((s.attempts.filter((a) => a.score >= 1).length / served) * 100) : 0,
    timeTaken: `${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s`,
    rank: null,
    parts: [...byTopic].map(([name, t]) => ({ name, mine: Math.round((t.right / t.n) * 100), class: null })),
    questions: s.attempts.map((a, i) => ({
      n: i + 1, title: stems[i]?.stem ?? "Question no longer available", correct: a.score >= 1, seconds: Math.round(a.response_time_s ?? 0),
      feedback: a.feedback?.explanation ? plain(a.feedback.explanation) : null,
      ...reviewAnswers(a, stems[i], keys[i]),
    })),
    trend: [...same.map(trendOf), trendOf(s)],
    tip: misconception ? `Polaris noticed a pattern: ${misconception.replace(/_/g, " ")}. A short quiz on ${cat.skills.get(s.skill)?.name ?? readableSkill(s.skill)} will help.` : null,
  };
}

/* ------------------------------------------------------------------ teach-back */

/** A teach-back question as the student sees it before answering: no rubric and no model answer yet. */
export interface TeachbackQuestion { itemId: string; topic: string; text: string; terms: string[] }

interface FullOpenItem { stem: string; topic?: string; answer_key?: unknown; rubric?: { criterion_id: string; text: string }[] }

const openItem = (id: string) =>
  gateway<{ item: FullOpenItem }>("GET", `/assessment/items/${encodeURIComponent(id)}`, undefined, { query: { include_key: "true" } }).then((r) => r.item);

/** Words from the topic, for Whisper's vocabulary hint (it spells technical terms better when told them). */
const termsOf = (topic: string) => topic.split(/[^A-Za-z0-9'-]+/).filter((w) => w.length > 3).slice(0, 6);

/** A teach-back's questions, written by the assessment engine for the course (quiz id "t-<COURSE>"). */
export async function teachbackView(sid: string, quizId: string): Promise<{ title: string; course: string; questions: TeachbackQuestion[] }> {
  const scope = await scopeOf(sid, quizId);
  if (scope.format !== "teachback" || scope.kind !== "course") throw new BackendError(404, "NOT_FOUND", "No such teach-back.");
  const ids = await readyItems(sid, quizId, scope);
  const items = await Promise.all(ids.map(async (id) => ({ id, item: await openItem(id) })));
  const cat = await catalogue();
  return {
    title: cat.courses.get(scope.code)?.title ?? scope.code, course: scope.code,
    questions: items.map(({ id, item }) => ({ itemId: id, topic: item.topic || "Explain it", text: plain(item.stem), terms: termsOf(item.topic ?? "") })),
  };
}

/**
 * One spoken (or typed) answer, graded as a one-question quiz session: the engine's LLM judge scores it against the
 * rubric, mastery moves like for any quiz answer, and the plan is told. Only now are the key ideas and the model
 * answer sent, so they cannot be read before answering. An answer is judged once; the page locks it.
 */
export async function teachbackJudge(sid: string, quizId: string, itemId: string, answer: string, seconds?: number) {
  const scope = await scopeOf(sid, quizId);
  if (scope.format !== "teachback") throw new BackendError(404, "NOT_FOUND", "No such teach-back.");
  if (!(await scopeItems(sid, scope)).includes(itemId)) throw new BackendError(404, "NOT_FOUND", "No such question in this teach-back.");
  const s = await gateway<{ session_id: string }>("POST", `${A(sid)}/sessions`, {
    assessment_type: "quiz", item_ids: [itemId], serve: "fixed", min_items: 1, max_items: 1,
  });
  const base = `${A(sid)}/sessions/${encodeURIComponent(s.session_id)}`;
  await gateway("POST", `${base}/next`);
  const r = await gateway<{ score: number }>("POST", `${base}/attempts`, {
    item_id: itemId,
    // the engine needs a time for every answer (it refused one without: GRADING_ERROR); the page may send how long
    // the student took, else a minute is assumed
    submission: { answer_raw: answer, response_time_s: typeof seconds === "number" && seconds > 0 ? Math.min(7200, seconds) : 60 },
  });
  await gateway("POST", `${base}/finish`);
  const [session, item] = await Promise.all([
    gateway<{ attempts: { criterion_credit?: Record<string, number> }[] }>("GET", base),
    openItem(itemId),
    deliver(sid, s.session_id),
  ]);
  const credit = session.attempts[0]?.criterion_credit ?? {};
  return {
    score: Math.round((r.score ?? 0) * 100),
    points: (item.rubric ?? []).map((p) => ({ label: plain(p.text), met: (credit[p.criterion_id] ?? 0) >= 0.5 })),
    model: typeof item.answer_key === "string" ? plain(item.answer_key) : "",
  };
}
