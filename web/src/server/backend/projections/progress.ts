/** Progress projection (PROG-001..013) in the original ProgressData shape: mastery signals, skill gaps, the plan and
 *  its last change, quiz results and done study blocks. No service holds cohort data, grades or topic completion:
 *  class figures are null, grades are "—" and topics done are 0. */
import type { ProgressData } from "@/features/progress/types";
import { events } from "../calendar";
import { courseOfSession } from "../quizbook";
import { catalogue, readableSkill } from "../catalogue";
import { gateway } from "../client";
import { currentPlan, semesterNumber, type PlanRecord } from "../profile";
import { termAt, weekOf } from "../term";
import { wb, type AssignmentRow, type StudyRow } from "../workbook";
import { goals as goalReadiness, syllabus as syllabusTopics } from "./dashboard";

const DAY = 86_400_000;
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dm = (d: Date) => `${d.getDate()} ${MONTHS[d.getMonth()]}`;

interface Gap { skill_id: string; target: number; current: number; gap: number; goal_id: string | null; essential: boolean }
interface Signal { skill: string; skill_name: string; p_mastery: number; n_attempts_total: number }
interface Summary { year_of_study: number | null; goals: { goal_id: string; name: string }[] }
interface SessionRow { session_id: string; status: string; created_at: string }
interface StoredSession { skill?: string; result?: { actual_score?: number; items_served?: number } | null; attempts?: { item_id: string; score?: number }[] }
interface ItemView { item: { item_id: string; format: string; topic: string; course_code: string; skill: string } }

const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());

/** What changed between the two latest plan versions, in course terms (PlanDiff of the committed versions). */
function planChanges(before: PlanRecord | null, after: PlanRecord, title: (code: string) => string) {
  if (!before) return [];
  const where = (p: PlanRecord) => new Map(p.semester_plan.terms.flatMap((t) => t.courses.map((c) => [c.code, { term: t.term, why: c.why }] as const)));
  const a = where(before);
  const b = where(after);
  const out: { title: string; before: string; after: string; why: string }[] = [];
  for (const [code, x] of b) {
    const old = a.get(code);
    if (!old) out.push({ title: `${code} ${title(code)}`.trim(), before: "not planned", after: x.term, why: x.why });
    else if (old.term !== x.term) out.push({ title: `${code} ${title(code)}`.trim(), before: old.term, after: x.term, why: x.why });
  }
  for (const [code, x] of a) if (!b.has(code)) out.push({ title: `${code} ${title(code)}`.trim(), before: x.term, after: "removed", why: x.why });
  const wa = before.weekly_plan?.items.length ?? 0;
  const wb = after.weekly_plan?.items.length ?? 0;
  if (wa !== wb) out.push({ title: "Study items in the next two weeks", before: String(wa), after: String(wb), why: `Replanned after a ${after.trigger.replace(/_/g, " ").toLowerCase()}.` });
  return out;
}

/** Study this week: saved study sessions (timer, logged, study blocks done) plus done blocks never logged as one, by day
 *  and against last week; streak = consecutive days with study. Progress and the Dashboard both show these figures. */
function studyWeek(sessions: StudyRow[], occ: Awaited<ReturnType<typeof events>>, now: Date) {
  const today = midnight(now);
  const monday = new Date(today.getTime() - ((today.getDay() + 6) % 7) * DAY);
  const done = occ.filter((o) => o.type === "STUDY_BLOCK" && o.status === "DONE");
  const logged = new Set(sessions.map((s) => s.source_ref).filter(Boolean));
  const spans = [
    ...sessions.filter((s) => (s.minutes ?? 0) >= 1).map((s) => ({ at: new Date(s.started_at), hours: s.minutes! / 60 })),
    ...done.filter((o) => !logged.has(o.event_id)).map((o) => ({ at: o.at, hours: (o.until.getTime() - o.at.getTime()) / 3_600_000 })),
  ];
  const hoursIn = (from: Date, to: Date) => spans.filter((o) => o.at >= from && o.at < to).reduce((h, o) => h + o.hours, 0);
  // the whole week, Monday to Sunday: Sunday study counts too
  const days = DAYS.map((day, i) => {
    const from = new Date(monday.getTime() + i * DAY);
    return { day, hours: Math.round(hoursIn(from, new Date(from.getTime() + DAY)) * 10) / 10 };
  });
  const thisWeek = days.reduce((h, d) => h + d.hours, 0);
  const lastWeek = hoursIn(new Date(monday.getTime() - 7 * DAY), monday);   // last Monday to Sunday, like this week
  const last = Array.from({ length: 14 }, (_, i) => {
    const from = new Date(today.getTime() - (13 - i) * DAY);
    return spans.some((o) => o.at >= from && o.at.getTime() < from.getTime() + DAY);
  });
  let streak = 0;
  for (let i = last.length - 1; i >= 0 && last[i]; i--) streak++;
  return { done, days, hours: Math.round(thisWeek * 10) / 10, delta: Math.round((thisWeek - lastWeek) * 10) / 10, streak, last };
}

/** The calendar and saved sessions that studyWeek reads: the last three weeks and the coming fortnight. */
function studyRecords(studentId: string, now: Date) {
  const today = midnight(now);
  const monday = new Date(today.getTime() - ((today.getDay() + 6) % 7) * DAY);
  const since = new Date(monday.getTime() - 21 * DAY);
  return [
    events(studentId, since, new Date(today.getTime() + 15 * DAY)),
    wb<{ sessions: StudyRow[] }>(studentId, "GET", "/study", undefined, { since: since.toISOString(), limit: 1000 })
      .catch(() => ({ sessions: [] as StudyRow[] })),
  ] as const;
}

/** The Dashboard's "Studied this week" line, without the rest of the Progress projection. */
export async function studiedThisWeek(studentId: string, now = new Date()) {
  const [occ, saved] = await Promise.all(studyRecords(studentId, now));
  const { hours, streak } = studyWeek(saved.sessions, occ, now);
  return { hours, streak };
}

export async function progress(studentId: string, now = new Date()): Promise<ProgressData> {
  const sid = encodeURIComponent(studentId);
  const [cat, gaps, signals, record, academic, plan, occ, saved, termBlocks, work] = await Promise.all([
    catalogue(),
    gateway<{ gaps: Gap[] }>("GET", `/recommendation/students/${sid}/gaps`),
    gateway<{ skills: Signal[] }>("GET", `/assessment/students/${sid}/signals`),
    gateway<{ summary: Summary; sessions?: SessionRow[] }>("GET", `/assessment/students/${sid}`),
    gateway<{ cpi: number | null }>("GET", `/recommendation/students/${sid}/record`).catch(() => null),
    currentPlan(studentId).catch(() => null),
    ...studyRecords(studentId, now),
    events(studentId, termAt(now).start, now),
    wb<{ assignments: AssignmentRow[] }>(studentId, "GET", "/assignments", undefined, { kind: "assignment", limit: 500 })
      .catch(() => ({ assignments: [] as AssignmentRow[] })),
  ]);
  const skillName = (id: string) => cat.skills.get(id)?.name ?? readableSkill(id);
  const courseTitle = (code: string) => cat.courses.get(code)?.title ?? "";

  const study = studyWeek(saved.sessions, occ, now);

  // Plan completed: minutes of study blocks done out of the minutes scheduled so far this term.
  const due = termBlocks.filter((o) => o.type === "STUDY_BLOCK");
  const minutes = (xs: typeof due) => Math.round(xs.reduce((a, o) => a + (o.until.getTime() - o.at.getTime()) / 60000, 0));
  const next = occ.filter((o) => o.type === "STUDY_BLOCK" && o.status !== "DONE" && o.at >= now).sort((a, b) => a.at.getTime() - b.at.getTime()).slice(0, 3)
    .map((o) => ({ title: o.title, at: dm(o.at) }));
  const previous = plan && plan.version > 1
    ? await gateway<{ plan: PlanRecord }>("GET", `/recommendation/students/${sid}/plan`, undefined, { query: { version: String(plan.version - 1) } })
      .then((r) => r.plan).catch(() => null)
    : null;
  const changes = plan ? planChanges(previous, plan.plan, courseTitle) : [];

  // Quizzes: finished sessions with a stored result, oldest first, out of 10.
  const finished = (record.sessions ?? []).filter((s) => s.status === "finished").sort((a, b) => a.created_at.localeCompare(b.created_at)).slice(-12);
  const stored = await Promise.all(finished.map((s) =>
    gateway<StoredSession>("GET", `/assessment/students/${sid}/sessions/${encodeURIComponent(s.session_id)}`).then((r) => ({ s, r })).catch(() => null)));
  const term = termAt(now);
  const terms = plan?.plan.semester_plan.terms ?? [];
  const current = terms.find((t) => t.courses.some((c) => c.reason_trace?.rule_ids?.includes("CURRENT_TERM_LOCK"))) ?? terms[0];
  const codes = current?.courses.map((c) => c.code) ?? [];
  const bySkill = new Map((current?.courses ?? []).flatMap((c) => (c.reason_trace?.gap_skill ? [[c.reason_trace.gap_skill, c.code] as const] : [])));
  const taken = await Promise.all(stored.map((x) => (x ? courseOfSession(x.r, codes, bySkill) : "SKILLS")));
  const points = stored.flatMap((x, i) => {
    const res = x?.r.result;
    if (!x || !res?.items_served) return [];
    return [{ id: x.s.session_id, number: `Q${i + 1}`, code: taken[i], topic: x.r.skill ? skillName(x.r.skill) : "Practice",
      week: Math.max(1, weekOf(new Date(x.s.created_at), term)), takenAt: dm(new Date(x.s.created_at)),
      mine: Math.round(((res.actual_score ?? 0) / res.items_served) * 100) / 10, class: null }];
  });
  const answered = stored.flatMap((x) => x?.r.attempts ?? []);
  const itemIds = [...new Set(answered.map((t) => t.item_id))].slice(-80);
  const items = new Map((await Promise.all(itemIds.map((id) =>
    gateway<ItemView>("GET", `/assessment/items/${encodeURIComponent(id)}`).then((r) => [id, r.item] as const).catch(() => null))))
    .filter((x): x is NonNullable<typeof x> => x !== null));
  const practisedTopics = new Map<string, Set<string>>();
  const byFormat = new Map<string, { n: number; right: number }>();
  for (const t of answered) {
    const it = items.get(t.item_id);
    if (!it) continue;
    if (it.course_code && it.topic) practisedTopics.set(it.course_code, (practisedTopics.get(it.course_code) ?? new Set()).add(it.topic.toLowerCase()));
    const f = byFormat.get(it.format) ?? { n: 0, right: 0 };
    byFormat.set(it.format, { n: f.n + 1, right: f.right + (t.score ?? 0) });
  }
  const FORMAT_LABEL: Record<string, string> = { mcq_4: "Multiple choice", numeric: "Calculation", code: "Coding", staged: "Multi-step", short_text: "Written", rubric_task: "Design task" };
  const tested = signals.skills.filter((s) => s.n_attempts_total > 0).sort((a, b) => b.p_mastery - a.p_mastery);
  const average = points.length ? Math.round((points.reduce((a, p) => a + p.mine, 0) / points.length) * 10) / 10 : 0;

  // Goal readiness and the goal's requirements.
  const named = record.summary.goals.map((g) => ({ id: g.goal_id, name: g.name }));
  const readiness = named.length ? await goalReadiness(studentId, named).catch(() => []) : [];
  const reqs = named.flatMap((g) => cat.goals.get(g.id)?.requirements ?? []);
  const courseFor = (skill: string) => terms.flatMap((t) => t.courses).find((c) => c.reason_trace?.gap_skill === skill)?.code;
  // The same cleaned topic list the Dashboard and course pages count.
  const syllabus = new Map(await Promise.all((current?.courses ?? []).map(async (c) => [c.code, (await syllabusTopics(c.code)).length] as const)));

  return {
    student: `${named.map((g) => g.name).join(" · ") || "No goal set"} · skill levels from ${signals.skills.reduce((n, s) => n + s.n_attempts_total, 0)} graded answers`,
    semester: semesterNumber(record.summary.year_of_study ?? null, current?.term ?? null) ?? 0,
    update: {
      summary: plan ? `Plan v${plan.version} after a ${plan.plan.trigger.replace(/_/g, " ").toLowerCase()}: ${changes.length ? `${changes.length} change${changes.length === 1 ? "" : "s"}` : "no course changes"}.` : "No plan yet.",
      changes,
      version: plan?.version ?? null, previousVersion: plan && plan.version > 1 ? plan.version - 1 : null,
      at: plan?.plan.created_at ?? null, trigger: plan?.plan.trigger ?? null,
    },
    plan: { done: minutes(due.filter((o) => o.status === "DONE")), total: minutes(due) },
    next,
    cpi: academic?.cpi ?? null,
    study: { hours: study.hours, delta: study.delta, days: study.days },
    streak: { days: study.streak, last: study.last },
    quiz: { average, classAverage: null, delta: points.length > 1 ? Math.round((points[points.length - 1].mine - points[0].mine) * 10) / 10 : 0, points },
    // topics practised: syllabus topics that came up in the student's answered quiz questions; the grade column is
    // the current mastery estimate of the course's skill (no letter grade exists until the course is graded)
    courses: (current?.courses ?? []).map((c) => {
      const sig = c.reason_trace?.gap_skill ? signals.skills.find((x) => x.skill === c.reason_trace?.gap_skill) : undefined;
      return { code: c.code, name: courseTitle(c.code) || c.code, done: Math.min(practisedTopics.get(c.code)?.size ?? 0, syllabus.get(c.code) ?? 0),
        total: syllabus.get(c.code) ?? 0, grade: sig && sig.n_attempts_total ? `${Math.round(sig.p_mastery * 100)}% skill level` : "—" };
    }),
    readiness: {
      value: readiness.length ? Math.round(readiness.reduce((a, g) => a + g.progress, 0) / readiness.length) : 0,
      target: readiness.map((g) => `${g.title}: ${g.note}`).join(" · ") || "No goal set",
    },
    // the assessment engine's mastery estimate, averaged over the skills that have graded answers: no estimate is
    // shown for skills never tested (a prior is not a measurement)
    curriculum: (() => {
      return { value: tested.length ? Math.round((tested.reduce((a, s) => a + s.p_mastery, 0) / tested.length) * 100) : null,
        skills: tested.length };
    })(),
    strengths: tested.slice(0, 3).map((s) => ({ title: s.skill_name, value: Math.round(s.p_mastery * 100), detail: `Based on ${s.n_attempts_total} answer${s.n_attempts_total === 1 ? "" : "s"}` })),
    // lowest quiz-based mastery, among the skills that are not already strengths
    needsWork: tested.slice(3).reverse().slice(0, 3).map((s) => ({ name: s.skill_name, have: Math.round(s.p_mastery * 100), note: `Based on ${s.n_attempts_total} answer${s.n_attempts_total === 1 ? "" : "s"}` })),
    skillGaps: gaps.gaps.slice(0, 6).map((g) => ({
      name: skillName(g.skill_id), have: g.target ? Math.min(100, Math.round((g.current / g.target) * 100)) : 0,
      note: `${g.current === 0 ? `You are at the start (level 0 of ${g.target}).` : `You are at level ${g.current} of ${g.target}.`} ${g.goal_id ? "Your goal" : "Graduation"} needs level ${g.target}.${g.essential ? " One of the skills it needs most." : ""}`,
    })),
    gaps: reqs.map((r) => {
      const g = gaps.gaps.find((x) => x.skill_id === r.skill_id);
      const have = g ? g.current : r.target_level;
      return { criterion: skillName(r.skill_id), skillId: r.skill_id, need: `Level ${r.target_level}${r.essential ? " (needed most)" : ""}`, have: `Level ${have}`,
        met: Math.min(100, Math.round((have / r.target_level) * 100)) };
    }),
    assignments: (() => {
      const all = work.assignments.filter((a) => a.status !== "cancelled");
      const done = all.filter((a) => a.status === "submitted" || a.status === "graded");
      const onTime = done.filter((a) => !a.due_at || (a.completed_at && a.completed_at <= a.due_at));
      const early = done.filter((a) => a.due_at && a.completed_at && Date.parse(a.due_at) - Date.parse(a.completed_at) > 86_400_000);
      const scored = all.filter((a) => a.score !== null);
      const avg = (rows: AssignmentRow[]) => (rows.length ? Math.round((rows.reduce((x, a) => x + (a.score ?? 0), 0) / rows.length) * 100) : null);
      return { total: all.length, done: done.length, onTime: onTime.length, early: early.length, average: avg(scored),
        earlyAverage: avg(scored.filter((a) => early.includes(a))), otherAverage: avg(scored.filter((a) => !early.includes(a))) };
    })(),
    formats: [...byFormat].map(([f, v]) => ({ format: f, label: FORMAT_LABEL[f] ?? f, answered: v.n, accuracy: Math.round((v.right / v.n) * 100) }))
      .sort((a, b) => b.answered - a.answered),
    focus: gaps.gaps.filter((g) => g.essential).slice(0, 3).map((g) => ({
      title: skillName(g.skill_id), code: courseFor(g.skill_id), skillId: g.skill_id, forGoal: !!g.goal_id,
      why: `You are at level ${g.current} of ${g.target}. This is one of the skills your ${g.goal_id ? "goal" : "degree"} needs most.`,
    })),
  };
}
