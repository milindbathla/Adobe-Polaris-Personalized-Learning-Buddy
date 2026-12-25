/** Roadmap projections (R01-R08): the planner's committed plan, skill gaps and study blocks in the existing
 *  goal plan display type. Nothing here invents progress: course progress is unknown to the
 *  backend (shown as planned), skill progress is the gap engine's level against its target, and a study block
 *  counts as done only when the calendar says so. */
import type { Pillar, Plan, PlanItem, Span } from "@/features/roadmap/types";
import { events } from "../calendar";
import { catalogue, lectureUrl, readableSkill } from "../catalogue";
import { BackendError, gateway } from "../client";
import { currentPlan, semesterNumber, type PlanRecord, type PlanTerm } from "../profile";
import { goals as goalReadiness } from "./dashboard";
import { pickBlock } from "./timeline";

const DAY = 86_400_000;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

interface Gap { skill_id: string; target: number; current: number; gap: number; stream: string; goal_id: string | null; essential: boolean }

const PILLARS: Pillar[] = [
  { id: "degree", label: "Degree courses", short: "Degree" },
  { id: "skills", label: "Skills for your goal", short: "Skills" },
];

/** Planner term -> [start, exclusive end) in calendar months (EVEN = Jan-May, ODD = Jul-Dec, SUMMER = May-Jul). */
export function termSpan(term: string): { start: Date; end: Date } {
  const [y, half] = term.split("-");
  const year = Number(y);
  if (half === "EVEN") return { start: new Date(year, 0, 1), end: new Date(year, 5, 1) };
  if (half === "SUMMER") return { start: new Date(year, 4, 1), end: new Date(year, 7, 1) };
  return { start: new Date(year, 6, 1), end: new Date(year + 1, 0, 1) };
}

const iso = (d: Date) => d.toISOString();
const monthYear = (d: Date) => `${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
const title = (s: string) => s.charAt(0) + s.slice(1).replace(/_/g, " ").toLowerCase();
type Cat = Awaited<ReturnType<typeof catalogue>>;

/** The plan names open material by id only (the gateway has no resource titles), so it is worded from the id. */
function openTitle(cat: Cat, id: string) {
  const course = /^cres_([A-Z]+\d+[A-Z]?)-T\d+_(\w+)$/.exec(id);
  if (course) return `${cat.courses.get(course[1])?.title ?? course[1]} (open ${course[2].replace(/_/g, " ")})`;
  const named = cat.lectures.get(id)?.title;
  if (named) return named;
  return id.replace(/^nptel_course:/, "NPTEL course ").replace(/^res_/, "").replace(/_/g, " ");
}

/** The planner's reasons name skills by id. */
const plainSkills = (cat: Cat, text: string) =>
  text.replace(/\b(sk|cs|nc)_\w+/g, (id) => cat.skills.get(id)?.name ?? readableSkill(id));

interface Context {
  version: number;
  plan: PlanRecord;
  firstSemester: number;
  goalName: string;
  readiness: number | null;
  year: number;
  gaps: Gap[];
}

async function context(studentId: string): Promise<Context | null> {
  const record = await currentPlan(studentId);
  if (!record) return null;
  const sid = encodeURIComponent(studentId);
  const [cat, student, gaps] = await Promise.all([
    catalogue(),
    gateway<{ summary: { year_of_study: number | null; goals: { goal_id: string; name: string }[] } }>("GET", `/assessment/students/${sid}`),
    gateway<{ gaps: Gap[] }>("GET", `/recommendation/students/${sid}/gaps`),
  ]);
  // "custom:" refs are the student's short-term skill goals (D129): not a goal to name or measure readiness for
  const refs = record.plan.active_goal_refs.filter((r) => !r.startsWith("custom:"));
  const named = refs.map((r) => ({ id: r, name: cat.goals.get(r)?.name ?? r }));
  const readiness = named.length ? await goalReadiness(studentId, named).catch(() => []) : [];
  const firstTerm = record.plan.semester_plan.terms[0]?.term ?? null;
  return {
    version: record.version,
    plan: record.plan,
    firstSemester: semesterNumber(student.summary.year_of_study ?? null, firstTerm) ?? 1,
    goalName: named.map((g) => g.name).join(" · ") || "No goal set",
    year: student.summary.year_of_study ?? 0,
    readiness: readiness.length ? Math.round(readiness.reduce((a, g) => a + g.progress, 0) / readiness.length) : null,
    gaps: gaps.gaps,
  };
}

const isCurrentTerm = (t: PlanTerm) => t.courses.some((c) => c.reason_trace?.rule_ids?.includes("CURRENT_TERM_LOCK"));

/* ------------------------------------------------------------------ goal plan */

export async function goalPlan(studentId: string, now = new Date()): Promise<Plan | null> {
  const ctx = await context(studentId);
  if (!ctx) return null;
  const cat = await catalogue();
  const { plan } = ctx;
  const terms = plan.semester_plan.terms;
  const weekly = plan.weekly_plan?.items ?? [];
  const items: PlanItem[] = [];

  // Difficulty for the student: how far the skill an item works on is from its target level (no other measure exists).
  const difficulty = (skill: string | null | undefined): 1 | 2 | 3 => {
    const g = skill ? ctx.gaps.find((x) => x.skill_id === skill) : undefined;
    if (!g) return 1;
    return g.target - g.current >= 2 ? 3 : g.target - g.current >= 1 ? 2 : 1;
  };

  // Degree: one node per planned term, its courses below it.
  terms.forEach((t, i) => {
    const { start, end } = termSpan(t.term);
    const n = ctx.firstSemester + i;
    const parent = `t:${t.term}`;
    items.push({
      id: parent, pillar: "degree", kind: "Semester", title: `Semester ${n}`,
      note: `${t.total_credits} credits · ${monthYear(start)} to ${monthYear(new Date(end.getTime() - DAY))}`,
      start: iso(start), end: iso(end), progress: 0, difficulty: 2,
    });
    for (const c of t.courses) {
      items.push({
        id: `c:${t.term}:${c.code}`, pillar: "degree", parentId: parent, kind: "Course",
        title: `${c.code} ${cat.courses.get(c.code)?.title ?? ""}`.trim(), note: `${c.slot} · ${c.credits} credits · ${c.why}`,
        start: iso(start), end: iso(end), progress: 0, courseCode: c.code, difficulty: difficulty(c.reason_trace?.gap_skill),
        leadsTo: c.reason_trace?.gap_skill ? `Builds ${cat.skills.get(c.reason_trace.gap_skill)?.name ?? c.reason_trace.gap_skill}` : undefined,
      });
    }
    for (const o of t.open_courses) {
      items.push({
        id: `o:${t.term}:${o.resource_id}`, pillar: "degree", parentId: parent, kind: "Open course",
        title: openTitle(cat, o.resource_id), note: `${o.credits} credits · ${plainSkills(cat, o.why)}`,
        start: iso(start), end: iso(end), progress: 0, difficulty: 2,
      });
    }
  });

  // Skills: one node per gap skill the fortnight's study blocks work on, the blocks below it.
  const done = new Set<string>();
  let finished: Awaited<ReturnType<typeof events>> = [];
  const blockOf = new Map<string, string>();
  const moved = new Map<string, { at: Date; until: Date }>();
  const when = (w: (typeof weekly)[number]) => moved.get(w.rec_id)
    ?? { at: new Date(w.scheduled_time), until: new Date(Date.parse(w.scheduled_time) + w.minutes * 60_000) };
  let horizonStart = weekly.length ? new Date(Math.min(...weekly.map((w) => Date.parse(w.scheduled_time)))) : now;
  const horizonEnd = weekly.length ? new Date(Math.max(...weekly.map((w) => Date.parse(w.scheduled_time) + w.minutes * 60_000))) : now;
  if (weekly.length) {
    const from = Math.min(horizonStart.getTime() - DAY, now.getTime() - 7 * DAY);
    // read well past the fortnight, so a block the student moved later is still found
    const occ = await events(studentId, new Date(from), new Date(horizonEnd.getTime() + 180 * DAY)).catch(() => []);
    for (const o of occ) if (o.status === "DONE") done.add(o.event_id);
    finished = occ.filter((o) => o.type === "STUDY_BLOCK" && o.status === "DONE" && o.at.getTime() < horizonEnd.getTime() + DAY);
    // The planner's calendar blocks are named after the item; the weekly item's own event_id is often empty, so the
    // block is found by name.
    const blocks = occ.filter((o) => o.type === "STUDY_BLOCK");
    for (const w of weekly) {
      const found = pickBlock(blocks, w.rec_id, w.scheduled_time);
      if (found) blockOf.set(w.rec_id, found);
      // only the item's own block (version above 1: edited since the planner wrote it)
      const own = blocks.find((b) => b.event_id === (w.event_id || `evt_study_${w.rec_id}_v${ctx.version}`));
      if (own && own.version > 1) moved.set(w.rec_id, own);
    }
    // "Now" starts no later than a block moved earlier; its end stays, or it would swallow the current semester
    for (const w of weekly) if (when(w).at < horizonStart) horizonStart = when(w).at;
  }
  const bySkill = new Map<string, typeof weekly>();
  for (const w of weekly) {
    const skill = w.reason_trace?.gap_skill ?? w.skill_ids[0] ?? "other";
    bySkill.set(skill, [...(bySkill.get(skill) ?? []), w]);
  }
  const next = weekly.filter((w) => when(w).until > now)
    .sort((a, b) => when(a).at.getTime() - when(b).at.getTime())[0];
  for (const [skill, list] of bySkill) {
    const gap = ctx.gaps.find((g) => g.skill_id === skill);
    const parent = `s:${skill}`;
    const first = Math.min(...list.map((w) => when(w).at.getTime()));
    const last = Math.max(...list.map((w) => when(w).until.getTime()));
    items.push({
      id: parent, pillar: "skills", kind: "Skill",
      title: cat.skills.get(skill)?.name ?? readableSkill(skill),
      note: gap ? `Level ${gap.current} of ${gap.target}${gap.essential ? " · needed most" : ""}` : "No gap recorded",
      start: iso(new Date(first)), end: iso(new Date(last)),
      progress: gap && gap.target > 0 ? Math.min(100, Math.round((gap.current / gap.target) * 100)) : 0,
      difficulty: difficulty(skill),
    });
    for (const w of list) {
      const { at, until } = when(w);
      const minutes = Math.round((until.getTime() - at.getTime()) / 60_000);
      items.push({
        id: `w:${w.rec_id}`, pillar: "skills", parentId: parent, kind: title(w.format || w.kind),
        title: w.title || w.ref_id, note: `${minutes} min · ${at.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })}`,
        start: iso(at), end: iso(until),
        progress: done.has(w.event_id ?? blockOf.get(w.rec_id) ?? "") ? 100 : 0,
        current: w.rec_id === next?.rec_id || undefined, difficulty: difficulty(skill),
        refId: w.ref_id, recId: w.rec_id, eventId: w.event_id ?? blockOf.get(w.rec_id), watchUrl: lectureUrl(cat.lectures, w.ref_id, w.title),
      });
    }
  }

  // The planner drops an item once it is marked done; its block stays on the calendar as DONE, so show it from there.
  const shown = new Set(items.filter((i) => i.progress === 100).map((i) => i.eventId));
  for (const o of finished) {
    if (shown.has(o.event_id)) continue;
    const skill = o.links.skill_ids[0] ?? "other";
    const parent = `s:${skill}`;
    if (!items.some((i) => i.id === parent)) {
      const gap = ctx.gaps.find((g) => g.skill_id === skill);
      items.push({
        id: parent, pillar: "skills", kind: "Skill", title: cat.skills.get(skill)?.name ?? readableSkill(skill),
        note: gap ? `Level ${gap.current} of ${gap.target}${gap.essential ? " · needed most" : ""}` : "No gap recorded",
        start: iso(o.at), end: iso(o.until),
        progress: gap && gap.target > 0 ? Math.min(100, Math.round((gap.current / gap.target) * 100)) : 0,
        difficulty: difficulty(skill),
      });
    }
    items.push({
      id: `d:${o.event_id}`, pillar: "skills", parentId: parent, kind: title(o.subtype || "study"), title: o.title,
      note: `${Math.round((o.until.getTime() - o.at.getTime()) / 60000)} min · ${o.at.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })}`,
      start: iso(o.at), end: iso(o.until), progress: 100, difficulty: difficulty(skill),
      watchUrl: lectureUrl(cat.lectures, o.links.ref_id, o.title),
    });
    if (o.at < horizonStart) horizonStart = o.at;
  }

  const termSpans: Span[] = terms.map((t, i) => ({ label: `Sem ${ctx.firstSemester + i}`, ...stringSpan(termSpan(t.term)) }));
  // The fortnight's blocks can sit before the first planned term; give them their own column.
  const firstStart = termSpans[0] ? Date.parse(termSpans[0].start) : Infinity;
  if (weekly.length && horizonStart.getTime() < firstStart) {
    termSpans.unshift({ label: "Now", start: iso(startOfDay(horizonStart)), end: termSpans[0]?.start ?? iso(horizonEnd) });
  }
  const periods: Span[] = [];
  if (weekly.length) periods.push({ label: "Now", start: iso(startOfDay(horizonStart)), end: iso(startOfDay(new Date(horizonEnd.getTime() + DAY))) });
  terms.forEach((t, i) => {
    const s = termSpan(t.term);
    if (s.end.getTime() > (periods[0] ? Date.parse(periods[0].end) : 0)) {
      periods.push({ label: `Semester ${ctx.firstSemester + i}${isCurrentTerm(t) ? " (current)" : ""}`, ...stringSpan(s) });
    }
  });
  const lastEnd = terms.length ? termSpan(terms[terms.length - 1].term).end : horizonEnd;
  const goalAt = new Date(lastEnd.getFullYear(), lastEnd.getMonth() - 1, 1);

  return {
    pillars: PILLARS.filter((p) => items.some((i) => i.pillar === p.id)),
    goalAt: iso(goalAt),
    items,
    terms: termSpans,
    periods,
    goal: { title: ctx.goalName, percent: ctx.readiness ?? 0, by: monthYear(goalAt) },
  };
}

const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
const stringSpan = (s: { start: Date; end: Date }) => ({ start: iso(s.start), end: iso(s.end) });

/* ------------------------------------------------------------------ commands */

/** The planner's messages name streams, goals, skills, open material and terms by id. */
export const plainLines = (cat: Cat, lines: string[]) =>
  lines.map((l) => plainSkills(cat, l)
    .replace(/\bGOAL_PRIMARY\b/g, "Main goal").replace(/\bGOAL_SECONDARY\b/g, "Second goal")
    .replace(/\bEXPLORE\b/g, "Goal exploring").replace(/\bGRADUATION\b/g, "Degree")
    .replace(/\[c=([A-Z]+\d+[A-Z]?)\]/g, "($1)").replace(/\b(\d{4})-W(\d\d)\b/g, "Week $2 of $1")
    .replace(/\bgoal (G\w+):/g, (_, id) => `${cat.goals.get(id)?.name ?? "Your goal"}:`)
    .replace(/\b(cres_[\w-]+|nptel_course:\d+)/g, (id) => openTitle(cat, id))
    .replace(/\b(\d{4})-(EVEN|ODD|SUMMER)\b/g, (_, y, k) => `the ${k.toLowerCase()} term ${y}`));

/** Mark a recommended item done, remove it, or bring a removed one back; the planner replans (preferences.changed). */
export async function planCommand(studentId: string, action: "done" | "remove" | "restore", refId: string) {
  const body = action === "done" ? { completed_items: [refId] } : action === "remove" ? { reject_items: [refId] } : { unreject_items: [refId] };
  // The planner saves the preference first and keeps replanning after we stop waiting: a timeout is not a failure.
  const r = await gateway<{ replan?: { plan_version?: number; diff?: { explanations?: string[] } } }>("PATCH",
    `/recommendation/students/${encodeURIComponent(studentId)}/preferences`, body, { timeoutMs: 120_000 })
    .catch((e) => { if (e instanceof BackendError && e.code === "BACKEND_TIMEOUT") return null; throw e; });
  if (!r) return { version: null, explanations: [], replanning: true };
  return { version: r.replan?.plan_version ?? null, explanations: plainLines(await catalogue(), r.replan?.diff?.explanations ?? []) };
}
