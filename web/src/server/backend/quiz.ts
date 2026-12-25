/**
 * Quiz adapter (Q01-Q08) over the assessment engine. Practice is sequential: the engine serves one pending item at a
 * time, grades each attempt deterministically (LLM judge only for open answers) and decides when to stop.
 *
 * Every session read is whitelisted: the stored session holds the pending item, frozen predictions and judge runs,
 * which must not reach the browser.
 */
import { BackendError, gateway } from "./client";
import { catalogue, readableSkill } from "./catalogue";
import { currentPlan } from "./profile";

const A = (sid: string) => `/assessment/students/${encodeURIComponent(sid)}`;

export interface StudentItem {
  item_id: string; version: number; format: string; stem: string; skill: string; bloom_level: number; topic: string;
  course_code: string; expected_time_s: number; options: { option_id: string; text: string }[];
  stages: { stage_id: string; prompt: string }[]; n_hints: number; answer_unit: string; rubric_criteria: string[];
}

export function itemView(it: StudentItem) {
  return {
    itemId: it.item_id, format: it.format, stem: it.stem, skill: it.skill, topic: it.topic, courseCode: it.course_code,
    expectedTimeS: it.expected_time_s, options: it.options.map((o) => ({ id: o.option_id, text: o.text })),
    stages: it.stages.map((s) => ({ id: s.stage_id, prompt: s.prompt })), unit: it.answer_unit,
    rubric: it.rubric_criteria, hints: it.n_hints,
  };
}

/** Pick the skill a practice quiz should exercise: explicit skill, else the plan's gap skill for the course,
 *  else the first skill the assessment KB maps to the course. */
async function skillFor(sid: string, courseCode?: string, skillId?: string, format?: QuizFormat): Promise<{ skill: string; course: string }> {
  const cat = await catalogue();
  if (skillId) {
    if (!cat.skills.has(skillId)) throw new BackendError(422, "UNKNOWN_SKILL", `No skill ${skillId}.`);
    return { skill: skillId, course: "" };
  }
  if (!courseCode) throw new BackendError(422, "INVALID_ARGUMENTS", "Give a course or a skill to practise.");
  const plan = await currentPlan(sid).catch(() => null);
  const placed = plan?.plan.semester_plan.terms.flatMap((t) => t.courses).find((c) => c.code === courseCode);
  const record = await gateway<CourseSkills>("GET", `/assessment/courses/${encodeURIComponent(courseCode)}`).catch(() => null);
  const skill = courseQuizSkill(record, placed?.reason_trace?.gap_skill, format);
  if (!skill) throw new BackendError(422, "NO_SKILL_MAPPING", `${courseCode} has no skill mapped in the knowledge base yet, so a quiz can't be built for it.`);
  // Only syllabus courses (kb.catalogue_course) can ground items on their topics.
  return { skill, course: record ? courseCode : "" };
}

/** Whether this server runs student code. When it does not, no coding question is offered or served. */
export const codeRuns = () => gateway<{ server_code_execution: boolean }>("GET", "/assessment/capabilities")
  .then((r) => r.server_code_execution === true).catch(() => false);
export const CODING_OFF = "Coding questions are switched off on this server.";

/** Q01: blueprint (deterministic) + background generation job. */
/** The engine formats a quiz format asks for: "mixed" splits the questions across them. */
// teachback: open "explain it" questions the engine writes with a rubric and a model answer, judged by its LLM judge
export const ENGINE_FORMATS = { mcq: ["mcq_4"], numeric: ["numeric"], code: ["code"], mixed: ["mcq_4", "numeric", "code"], teachback: ["short_text"] } as const;
export type QuizFormat = keyof typeof ENGINE_FORMATS;

export async function startJob(sid: string, opts: { courseCode?: string; skillId?: string; count?: number; format?: QuizFormat; topic?: string }) {
  // a picked syllabus topic carries its own course and skill; otherwise the course or skill decides
  const { skill, course } = opts.topic && opts.courseCode && opts.skillId
    ? { skill: opts.skillId, course: opts.courseCode }
    : await skillFor(sid, opts.courseCode, opts.skillId, opts.format);
  const count = Math.min(10, Math.max(1, Math.round(opts.count ?? 5)));
  let formats: readonly string[] = ENGINE_FORMATS[opts.format ?? "mcq"];
  if (formats.includes("code") && !(await codeRuns())) formats = formats.filter((f) => f !== "code");
  if (!formats.length) throw new BackendError(422, "INVALID_ARGUMENTS", CODING_OFF);
  const cells = formats.map((format, i) => ({
    skill, format, bloom_level: format === "code" ? 3 : 2,
    count: Math.max(1, Math.floor(count / formats.length) + (i < count % formats.length ? 1 : 0)),
    ...(course ? { course_code: course } : {}),
    ...(course && opts.topic ? { topics: [opts.topic] } : {}),
  }));
  const bp = await gateway<{ slots: Record<string, unknown>[]; n_slots: number }>("POST", `${A(sid)}/blueprints`, {
    assessment_type: "quiz", cells,
  });
  const job = await gateway<{ job_id: string; status: string }>("POST", `${A(sid)}/generation-jobs`, { slots: bp.slots });
  return { jobId: job.job_id, status: job.status, slots: bp.n_slots, skill };
}

interface Job { job_id: string; student_id?: string; status: string; n_slots: number; done_slots: number;
  validated_item_ids: string[]; rejected_item_ids: string[]; error?: string | null }

/** Q02 with an ownership check: the internal job read takes only a job id. */
export async function ownedJob(sid: string, jobId: string): Promise<Job> {
  const job = await gateway<Job>("GET", `/assessment/jobs/${encodeURIComponent(jobId)}`);
  if (job.student_id !== sid) throw new BackendError(404, "NOT_FOUND", "No such quiz job.");
  return job;
}

export function jobView(j: Job) {
  return { jobId: j.job_id, status: j.status, slots: j.n_slots, done: j.done_slots,
    validated: j.validated_item_ids.length, rejected: j.rejected_item_ids.length, error: j.error ?? null };
}

/** Q03: a new session from a finished job's validated items only. */
export async function startSession(sid: string, jobId: string) {
  const job = await ownedJob(sid, jobId);
  if (job.status !== "done") throw new BackendError(409, "JOB_NOT_DONE", `The quiz is still ${job.status}.`);
  if (!job.validated_item_ids.length) throw new BackendError(422, "NO_ITEMS", "No questions passed validation. Try again.");
  const s = await gateway<{ session_id: string }>("POST", `${A(sid)}/sessions`, {
    assessment_type: "quiz", item_ids: job.validated_item_ids,
  });
  return { sessionId: s.session_id };
}

interface StoredAttempt { seq: number; item_id: string; score: number; option_chosen?: string | null; rapid_guess?: boolean }
interface StoredSession {
  session_id: string; status: string; assessment_type: string; skill: string; serve: string;
  min_items: number; max_items: number; items_served?: number; stop_reason?: string | null;
  attempts: StoredAttempt[]; pending: { item_id: string; seq: number } | null; result?: Record<string, unknown> | null;
  created_at?: string; finished_at?: string | null;
}

/** Q04: whitelisted session summary (no pending predictions, judge runs or keys). */
export async function session(sid: string, sessionId: string) {
  const s = await gateway<StoredSession>("GET", `${A(sid)}/sessions/${encodeURIComponent(sessionId)}`);
  const skillName = (await catalogue()).skills.get(s.skill)?.name ?? readableSkill(s.skill);
  return {
    sessionId: s.session_id, status: s.status, type: s.assessment_type, skill: s.skill, skillName,
    minItems: s.min_items, maxItems: s.max_items, stopReason: s.stop_reason ?? null,
    answered: s.attempts.map((a) => ({ seq: a.seq, itemId: a.item_id, score: a.score })),
    hasPending: Boolean(s.pending), finishedAt: s.finished_at ?? null,
    result: s.result ? resultView(s.result, s.attempts.length) : null,
  };
}

/** Q05: serve (or re-serve) the pending item. */
export async function next(sid: string, sessionId: string) {
  const r = await gateway<{ done: boolean; seq?: number; item?: StudentItem; stop_reason?: string }>("POST",
    `${A(sid)}/sessions/${encodeURIComponent(sessionId)}/next`);
  return r.done || !r.item ? { done: true, stopReason: r.stop_reason ?? null } : { done: false, seq: r.seq ?? 0, item: itemView(r.item) };
}

/** Q06: one graded attempt for the pending item. The submission keys follow the engine's grading contract. */
export async function attempt(sid: string, sessionId: string, b: Record<string, unknown>) {
  const itemId = typeof b.itemId === "string" ? b.itemId : "";
  if (!itemId) throw new BackendError(422, "INVALID_ARGUMENTS", "itemId is required");
  const submission: Record<string, unknown> = {
    response_time_s: typeof b.responseTimeS === "number" ? Math.max(0, Math.min(7200, b.responseTimeS)) : undefined,
    confidence: [1, 2, 3].includes(b.confidence as number) ? b.confidence : undefined,
    hints_requested: 0,
  };
  if (typeof b.optionId === "string") submission.option_chosen = b.optionId;
  if (typeof b.value === "number" || typeof b.value === "string") submission.answer_value = b.value;
  if (typeof b.text === "string") submission.answer_raw = b.text.slice(0, 8000);
  if (typeof b.code === "string") submission.code = b.code.slice(0, 20000);
  if (b.stages && typeof b.stages === "object") submission.stage_answers = b.stages;
  const r = await gateway<{
    attempt_id: string; score: number; score_note: string; misconception: string | null; next: string; stop_reason: string;
    feedback: { correct_answer: unknown; explanation: string };
  }>("POST", `${A(sid)}/sessions/${encodeURIComponent(sessionId)}/attempts`, { item_id: itemId, submission });
  return {
    attemptId: r.attempt_id, score: r.score, note: r.score_note, misconception: r.misconception,
    correctAnswer: r.feedback?.correct_answer ?? null, explanation: r.feedback?.explanation ?? "",
    finish: r.next === "assessment.finish_session", stopReason: r.stop_reason || null,
  };
}

function resultView(r: Record<string, unknown>, n: number) {
  const exp = r.expected_score_served as { value: number; margin: number } | undefined;
  return {
    itemsServed: (r.items_served as number) ?? n,
    score: (r.actual_score as number) ?? 0,
    expected: exp ? { value: exp.value, margin: exp.margin } : null,
    readiness: (r.goal_readiness as Record<string, number>) ?? {},
    learningGain: r.learning_gain ?? null,
  };
}

/** Q07: finish (terminal; repeating returns the same stored result). */
export async function finish(sid: string, sessionId: string) {
  const r = await gateway<Record<string, unknown> & { status: string; stop_reason: string;
    signals: { skill: string; skill_name?: string; p_mastery: number }[] }>("POST",
    `${A(sid)}/sessions/${encodeURIComponent(sessionId)}/finish`);
  return {
    status: r.status, stopReason: r.stop_reason, ...resultView(r, 0),
    skills: (r.signals ?? []).map((s) => ({ skill: s.skill, name: s.skill_name ?? s.skill, mastery: s.p_mastery })),
    delivery: await deliver(sid, sessionId),
  };
}

/** Evidence to the planner (bridge, idempotent per session): the plan adapts to the result. A failure is reported,
 *  not hidden, and the student can retry; the quiz result itself is already stored. */
export async function deliver(sid: string, sessionId: string): Promise<{ status: "delivered" | "failed"; message?: string }> {
  try {
    await gateway("POST", "/bridge/assessment-to-recommendation",
      { assessment_student_id: sid, recommendation_student_id: sid, session_id: sessionId });
    return { status: "delivered" };
  } catch (e) {
    return { status: "failed", message: e instanceof Error ? e.message : String(e) };
  }
}

export interface CourseSkills { skills: string[]; subject_skills?: string[]; quiz_skill?: string | null; code_skill?: string | null }

/** The skill a course quiz practises (and its answers credit): the plan's gap skill when it is one of the course's own
 *  subject skills; otherwise the engine's pick for the course (a coding quiz gets its computing subject). A generic
 *  programming skill (data structures and algorithms) only when the course maps to nothing else. */
export function courseQuizSkill(record: CourseSkills | null, gap?: string | null, format?: QuizFormat): string | undefined {
  if (gap && (!record?.subject_skills || record.subject_skills.includes(gap))) return gap;
  const pick = format === "code" ? record?.code_skill : record?.quiz_skill;
  return pick ?? gap ?? record?.skills?.[0];
}
