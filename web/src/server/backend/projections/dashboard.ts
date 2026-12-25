/** Dashboard projections (DASH-007/014/016): real plan, calendar and goal data in the existing display types. */
import type { GanttRow, Goal, ResumeItem, Roadmap, Schedule, ScheduleView, Semester } from "@/features/dashboard/types";
import { ROUTES } from "@/lib/constants";
import { events, type Occurrence } from "../calendar";
import { catalogue, courseTitle, readableSkill } from "../catalogue";
import { gateway } from "../client";
import { currentPlan, type PlanTerm } from "../profile";
import { webSettings } from "../settings";
import { workDue } from "./work-due";

const DAY = 86_400_000;
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const LONG_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

const dayMonth = (d: Date) => `${d.getDate()} ${MONTHS[d.getMonth()]}`;
const shortDate = (d: Date) => `${DAYS[d.getDay()]} ${dayMonth(d)}`;
function clock(d: Date) {
  const minutes = d.getMinutes() ? `:${String(d.getMinutes()).padStart(2, "0")}` : "";
  return `${d.getHours() % 12 || 12}${minutes} ${d.getHours() < 12 ? "am" : "pm"}`;
}

/* ------------------------------------------------------------------ roadmap */

/** Planner term "2027-EVEN" -> calendar months (EVEN = Jan-May, ODD = Jul-Dec, SUMMER = May-Jul). */
export function termMonths(term: string): { from: string; to: string } {
  const [year, half] = term.split("-");
  if (half === "EVEN") return { from: `Jan ${year}`, to: `May ${year}` };
  if (half === "SUMMER") return { from: `May ${year}`, to: `Jul ${year}` };
  return { from: `Jul ${year}`, to: `Dec ${year}` };
}

/** Syllabus topics per course from the assessment KB (the only per-course topic list the backend has). */
const syllabi = new Map<string, { at: number; value: Promise<string[]> }>();
export function syllabus(code: string): Promise<string[]> {
  // Syllabi change only when the KB is rebuilt: kept for five minutes, so each dashboard card does not ask again.
  const hit = syllabi.get(code);
  if (hit && Date.now() - hit.at < 300_000) return hit.value;
  const value = readSyllabus(code);
  syllabi.set(code, { at: Date.now(), value });
  return value;
}

async function readSyllabus(code: string): Promise<string[]> {
  const r = await gateway<{ topics?: string[] }>("GET", `/assessment/courses/${encodeURIComponent(code)}`).catch(() => null);
  const seen = new Set<string>();
  return (r?.topics ?? []).map((t) => t.replace(/^\[Weeks?[^\]]*\]\s*/i, "").replace(/\s+/g, " ").trim())
    .filter((t) => t.length > 1 && t.length <= 160 && !seen.has(t.toLowerCase()) && seen.add(t.toLowerCase()));
}

interface QuizSession { session_id: string; status: string; created_at: string }
interface QuizAttempts { attempts?: { item_id: string; score?: number }[] }
interface ItemTopic { item: { course_code: string; topic: string } }

/**
 * Mastered syllabus topics per course, from the student's graded quiz answers: each answered item carries the course
 * and the syllabus topic it was written for (assessment item view: topic_matched). Keys are lower-case topics.
 * A topic counts once it has `min_answers` graded answers with at least `min_share` right (config/thresholds.yaml
 * web.topics_mastered); answering once, what the Progress tab counts as "practised", is not mastery.
 */
export async function masteredTopics(studentId: string): Promise<Map<string, Set<string>>> {
  const { minAnswers: MASTERED_MIN_ANSWERS, minShare: MASTERED_MIN_SHARE, itemCap: MASTERED_ITEM_CAP } = webSettings().topicsMastered;
  const sid = encodeURIComponent(studentId);
  const record = await gateway<{ sessions?: QuizSession[] }>("GET", `/assessment/students/${sid}`).catch(() => null);
  const sessions = await Promise.all((record?.sessions ?? []).map((s) =>
    gateway<QuizAttempts>("GET", `/assessment/students/${sid}/sessions/${encodeURIComponent(s.session_id)}`).catch(() => null)));
  const answers = sessions.flatMap((s) => s?.attempts ?? []).filter((a) => typeof a.score === "number");
  const ids = [...new Set(answers.map((a) => a.item_id))].slice(-MASTERED_ITEM_CAP);
  const items = new Map((await Promise.all(ids.map((id) =>
    gateway<ItemTopic>("GET", `/assessment/items/${encodeURIComponent(id)}`).then((r) => [id, r.item] as const).catch(() => null))))
    .filter((x): x is NonNullable<typeof x> => x !== null));
  const tally = new Map<string, { n: number; right: number }>();
  for (const a of answers) {
    const it = items.get(a.item_id);
    if (!it?.course_code || !it.topic) continue;
    const key = `${it.course_code}\u0000${it.topic.toLowerCase()}`;
    const t = tally.get(key) ?? { n: 0, right: 0 };
    tally.set(key, { n: t.n + 1, right: t.right + Math.max(0, Math.min(1, a.score ?? 0)) });
  }
  const out = new Map<string, Set<string>>();
  for (const [key, t] of tally) {
    if (t.n < MASTERED_MIN_ANSWERS || t.right / t.n < MASTERED_MIN_SHARE) continue;
    const [course, topic] = key.split("\u0000");
    out.set(course, (out.get(course) ?? new Set()).add(topic));
  }
  return out;
}

/** Planned terms in the original Semester shape. Topic totals are the syllabus size; topicsDone counts the syllabus
 *  topics mastered in quizzes (masteredTopics), and "next up" is the first syllabus topic not mastered yet. */
export async function termSemesters(terms: PlanTerm[], firstSemester: number,
  mastered: Map<string, Set<string>> = new Map()): Promise<Semester[]> {
  const cat = await catalogue();
  const topics = new Map(await Promise.all([...new Set(terms.flatMap((t) => t.courses.map((c) => c.code)))]
    .map(async (code) => [code, await syllabus(code)] as const)));
  return terms.map((t, i) => {
    const current = t.courses.some((c) => c.reason_trace?.rule_ids?.includes("CURRENT_TERM_LOCK"));
    return {
      n: firstSemester + i,
      ...termMonths(t.term),
      status: current ? "current" : "planned",
      courses: t.courses.map((c) => {
        const syl = topics.get(c.code) ?? [];
        const done = mastered.get(c.code) ?? new Set<string>();
        const isDone = (topic: string) => done.has(topic.toLowerCase());
        return {
          code: c.code, name: cat.courses.get(c.code)?.title ?? c.code,
          topicsTotal: syl.length, topicsDone: syl.filter(isDone).length, nextUp: syl.find((x) => !isDone(x)) ?? syl[0],
        };
      }),
      facts: [
        { label: "Credits", value: String(t.total_credits) },
        { label: "Courses", value: String(t.courses.length) },
        { label: "Open courses", value: String(t.open_courses.length) },
      ],
    } satisfies Semester;
  });
}

/** Institute grade -> points (the 10-point scale the simulations and the Progress tab use). S, X, audit or a missing grade
 *  are not in it, so they are left out of SPI. */
const GRADE_POINTS: Record<string, number> = { "A*": 10, A: 10, "B+": 9, B: 8, "C+": 7, C: 6, "D+": 5, D: 4, E: 2, F: 0 };
interface RecordRow { completed: { code: string; grade: string; term: string; credits: number }[] }

const termIndex = (term: string) => { const [y, h] = term.split("-"); return Number(y) * 2 + (h === "ODD" ? 1 : 0); };

/** Finished semesters from the student's completed course records (what onboarding and the grade card read in),
 *  numbered backwards from the first planned term. SPI = sum(points x credits) / graded credits; CPI is the same, running. */
async function pastSemesters(studentId: string, anchorTerm: string | undefined, anchorSemester: number): Promise<Semester[]> {
  if (!anchorTerm) return [];
  const rec = await gateway<RecordRow>("GET", `/recommendation/students/${encodeURIComponent(studentId)}/record`).catch(() => null);
  const cat = await catalogue();
  const byTerm = new Map<string, RecordRow["completed"]>();
  for (const c of rec?.completed ?? []) {
    if (!/^\d{4}-(ODD|EVEN)$/.test(c.term ?? "") || termIndex(c.term) >= termIndex(anchorTerm)) continue;
    byTerm.set(c.term, [...(byTerm.get(c.term) ?? []), c]);
  }
  let points = 0, graded = 0;
  return [...byTerm].sort(([a], [b]) => termIndex(a) - termIndex(b)).map(([term, list]) => {
    const n = anchorSemester - (termIndex(anchorTerm) - termIndex(term));
    const counts = (c: RecordRow["completed"][number]) => (c.grade ?? "").toUpperCase() in GRADE_POINTS && c.credits > 0;
    const termPoints = list.filter(counts).reduce((a, c) => a + GRADE_POINTS[c.grade.toUpperCase()] * c.credits, 0);
    const termGraded = list.filter(counts).reduce((a, c) => a + c.credits, 0);
    points += termPoints; graded += termGraded;
    const credits = list.reduce((a, c) => a + (c.credits || 0), 0);
    return {
      n, ...(n < 1 && { termName: term.replace(/^(\d{4})-(ODD|EVEN)$/, (_, y, h) => `${h === "ODD" ? "Odd" : "Even"} ${y}`) }),
      ...termMonths(term), status: "completed",
      spi: termGraded ? (termPoints / termGraded).toFixed(2) : undefined,
      cpi: graded ? (points / graded).toFixed(2) : undefined,
      courses: list.map((c) => ({
        code: c.code, name: cat.courses.get(c.code)?.title ?? c.code, topicsTotal: 0, topicsDone: 0,
        grade: c.grade || undefined, credits: c.credits, counted: counts(c),
      })),
      facts: [{ label: "Credits", value: String(credits) }, { label: "Courses", value: String(list.length) }],
    } satisfies Semester;
  });
}

export async function roadmap(studentId: string, semester: number | null, year: number | null, goals: string[]): Promise<Roadmap> {
  const plan = await currentPlan(studentId);
  if (!plan) return { headline: "No plan yet", yearLabel: year ? `Year ${year}` : "", semesters: [] };
  const semesters = await termSemesters(plan.plan.semester_plan.terms, semester ?? 1,
    await masteredTopics(studentId).catch(() => new Map<string, Set<string>>()));
  const past = await pastSemesters(studentId, plan.plan.semester_plan.terms[0]?.term, semester ?? 1);
  return {
    headline: `${goals.join(" · ") || "No goal set"} · plan v${plan.version}`,
    yearLabel: year ? `Year ${year}` : "",
    semesters: [...past, ...semesters],
  };
}

/* ------------------------------------------------------------------ schedule */

const EXAM_SUBTYPES = /QUIZ|EXAM|MIDSEM|ENDSEM|TEST|VIVA/;
const DEADLINE_SUBTYPES = /ASSIGNMENT|PROJECT|DEADLINE|SUBMISSION|HOMEWORK/;
const CLASS_SUBTYPES = /LECTURE|LAB|TUTORIAL/;

/**
 * "days": seven days from today (the Day tab cuts its day from this);
 * "week": the calendar week, Monday to Sunday, the same weeks the Month tab counts, so the two tabs agree;
 * "month": five calendar weeks, from two weeks before the current one.
 */
function view(kind: "days" | "week" | "month", at: Date, occ: Occurrence[], due: Awaited<ReturnType<typeof workDue>>): ScheduleView {
  // `at` picks the range shown; "Today" and the now-line always follow the real clock.
  const now = new Date();
  const today = new Date(at.getFullYear(), at.getMonth(), at.getDate());
  const monday = new Date(today.getTime() - ((today.getDay() + 6) % 7) * DAY);
  const from = kind === "days" ? today : kind === "week" ? monday : new Date(monday.getTime() - 14 * DAY);
  const step = kind === "month" ? 7 : 1;
  const count = kind === "month" ? 5 : 7;
  const span = step * count * DAY;
  const to = new Date(from.getTime() + span);
  const raw = (d: Date) => ((d.getTime() - from.getTime()) / span) * 100;
  const pct = (d: Date) => Math.min(100, Math.max(0, raw(d)));
  const inside = occ.filter((o) => o.at < to && o.until > from);

  /** "Fri 4 Dec, 18:00 to 18:45"; the second date only when it is another day. */
  const timeSpan = (a: Date, b: Date) => `${shortDate(a)}, ${clock(a)}${b > a ? ` to ${shortDate(a) === shortDate(b) ? "" : `${shortDate(b)}, `}${clock(b)}` : ""}`;
  const marker = (o: Occurrence): GanttRow => {
    const multiDay = o.until.getTime() - o.at.getTime() > DAY;
    return {
      id: `${o.event_id}@${o.at.toISOString()}`,
      href: o.links.course_code ? ROUTES.course(o.links.course_code) : ROUTES.timeline,
      title: o.title,
      subtitle: o.all_day ? shortDate(o.at) : `${shortDate(o.at)}, ${clock(o.at)}`,
      summary: multiDay ? `${shortDate(o.at)} to ${shortDate(o.until)}` : `${shortDate(o.at)} at ${clock(o.at)}`,
      when: o.all_day ? undefined : timeSpan(o.at, o.until),
      bar: multiDay ? { from: pct(o.at), to: pct(o.until), progress: 0, clippedStart: raw(o.at) < 0, openEnd: raw(o.until) > 100 } : undefined,
      markers: raw(o.at) >= 0 && raw(o.at) <= 100 ? [{ at: pct(o.at), filled: o.lock === "HARD", label: o.subtype?.replace(/_/g, " ").toLowerCase() }] : [],
    };
  };

  // Each calendar event goes in one place only, so nothing is counted twice and nothing is left out.
  const group = (o: Occurrence) => {
    const sub = o.subtype ?? "";
    if (o.type === "STUDY_BLOCK") return "study";
    if (EXAM_SUBTYPES.test(sub)) return "exams";
    if (DEADLINE_SUBTYPES.test(sub) || o.type === "CAREER") return "deadlines";
    if (o.type === "COMPETITIVE_EXAM" || o.type === "ASSESSMENT") return "exams";
    if (CLASS_SUBTYPES.test(sub)) return "class";
    // term-long academic bars would fill the row without saying anything to do
    return o.type === "ACADEMIC" && o.until.getTime() - o.at.getTime() > 7 * DAY ? null : "other";
  };
  // Workbook assignments, quizzes and projects with a due date in range, as diamonds.
  const work = (quiz: boolean): GanttRow[] => due.filter((d) => (d.kind === "quiz") === quiz && d.at >= from && d.at < to).map((d) => ({
    id: d.id,
    href: `${ROUTES.workbook}?tab=${quiz ? `quizzes&open=a-${d.id}` : `assignments&open=${d.id}`}`,
    title: d.title,
    subtitle: `${d.courseCode ? `${d.courseCode} · ` : ""}${shortDate(d.at)}, ${clock(d.at)}`,
    summary: `${d.done ? "Done, was due" : "Due"} ${shortDate(d.at)} at ${clock(d.at)}`,
    markers: [{ at: pct(d.at), filled: d.done, label: d.kind }],
  }));
  const first = (r: GanttRow) => r.markers[0]?.at ?? r.bar?.from ?? 0;
  const byTime = (a: GanttRow, b: GanttRow) => first(a) - first(b);

  const exams = [...inside.filter((o) => group(o) === "exams").map(marker), ...work(true)].sort(byTime);
  const deadlines = [...inside.filter((o) => group(o) === "deadlines").map(marker), ...work(false)].sort(byTime);
  const personal = inside.filter((o) => group(o) === "other").map(marker);

  const blocks = new Map<string, Occurrence[]>();
  for (const o of inside.filter((x) => x.type === "STUDY_BLOCK")) blocks.set(o.title, [...(blocks.get(o.title) ?? []), o]);
  const studyPlan: GanttRow[] = [...blocks.entries()].map(([title, list]) => {
    const first = list[0].at;
    const last = list[list.length - 1].until;
    const done = list.filter((o) => o.status === "DONE").length;
    const progress = Math.round((done / list.length) * 100);
    const minutes = list.reduce((m, o) => m + (o.until.getTime() - o.at.getTime()) / 60000, 0);
    return {
      id: list[0].event_id,
      href: ROUTES.timeline,
      title,
      subtitle: `${list.length} block${list.length > 1 ? "s" : ""} · ${Math.round(minutes)} min`,
      summary: `${shortDate(first)} to ${shortDate(last)}, ${done} of ${list.length} done`,
      when: `${timeSpan(first, last)} · ${done} of ${list.length} done`,
      bar: { from: pct(first), to: pct(last), progress, clippedStart: raw(first) < 0, openEnd: raw(last) > 100 },
      markers: list.map((o) => ({ at: pct(o.at), filled: o.status === "DONE" })),
    };
  });

  const columns = Array.from({ length: count }, (_, i) => {
    const date = new Date(from.getTime() + i * step * DAY);
    const current = now >= date && now.getTime() < date.getTime() + step * DAY;
    if (kind !== "month") return { top: current ? "Today" : DAYS[date.getDay()], bottom: String(date.getDate()), current, hatched: date.getDay() === 0 };
    return { top: `Wk of`, bottom: dayMonth(date), current, hatched: false };
  });
  const sessions = inside.filter((o) => group(o) === "class");
  const classes = columns.map((_, i) => {
    const a = from.getTime() + i * step * DAY;
    return sessions.filter((o) => o.at.getTime() >= a && o.at.getTime() < a + step * DAY).length;
  });
  const items = exams.length + deadlines.length + studyPlan.length + personal.length;
  const last = new Date(to.getTime() - DAY);
  const total = classes.reduce((a, b) => a + b, 0);
  return {
    heading: kind === "month" ? LONG_MONTHS[at.getMonth()] : kind === "week" && !(now >= from && now < to) ? `Week of ${dayMonth(from)}` : "This week",
    range: `${dayMonth(from)} to ${dayMonth(last)}`,
    summary: `${items} item${items === 1 ? "" : "s"} · ${studyPlan.length} study topic${studyPlan.length === 1 ? "" : "s"} planned`,
    columns,
    // the month tab shows five weeks around today, not the calendar month, so it says so
    classTotal: kind === "month" ? `${total} in these 5 weeks` : `${total} this week`,
    classes,
    // each class at its time, so the Day tab can draw it (percentages of this view's range)
    sessions: sessions.map((o) => ({ title: o.title, from: pct(o.at), to: pct(o.until), time: `${clock(o.at)} to ${clock(o.until)}` })),
    now: { at: pct(now), label: kind === "month" ? "Today" : clock(now) },
    groups: [
      { key: "deadlines", label: "Deadlines", rows: deadlines },
      { key: "exams", label: "Exams and quizzes", rows: exams },
      { key: "studyPlan", label: "Study plan by Polaris", rows: studyPlan },
      ...(personal.length ? [{ key: "personal" as const, label: "Other events", rows: personal }] : []),
    ],
  };
}

export async function schedule(studentId: string, at = new Date()): Promise<Schedule> {
  const start = new Date(at.getTime() - 21 * DAY);
  const end = new Date(at.getTime() + 21 * DAY);
  const [occ, due] = await Promise.all([events(studentId, start, end), workDue(studentId)]);
  return { week: view("days", at, occ, due), calendarWeek: view("week", at, occ, due), month: view("month", at, occ, due) };
}

/* ------------------------------------------------------------------ goals */

interface Gap { skill_id: string; target: number; current: number; gap: number; goal_id: string | null; essential: boolean }

/** Goals (GO01): the student's goal profiles with readiness = share of essential target levels reached. */
export async function goals(studentId: string, goalRefs: { id: string; name: string }[]): Promise<Goal[]> {
  const [cat, gaps] = await Promise.all([
    catalogue(),
    gateway<{ gaps: Gap[]; excluded_skills?: string[] }>("GET", `/recommendation/students/${encodeURIComponent(studentId)}/gaps`),
  ]);
  const excluded = new Set(gaps.excluded_skills ?? []);
  return goalRefs.map((g) => {
    const essential = cat.goals.get(g.id)?.requirements.filter((r) => r.essential) ?? [];
    // A skill whose subject the student excluded is neither met nor planned: it leaves the average instead of
    // counting as met (it is absent from the gap list either way).
    const reqs = essential.filter((r) => !excluded.has(r.skill_id));
    const levels = reqs.map((r) => {
      const gap = gaps.gaps.find((x) => x.skill_id === r.skill_id);
      return gap ? Math.min(1, gap.current / r.target_level) : 1;   // not in the list and not excluded: at target
    });
    const met = levels.filter((x) => x >= 1).length;
    const progress = levels.length ? Math.round((levels.reduce((a, b) => a + b, 0) / levels.length) * 100) : 0;
    const skipped = essential.length - reqs.length;
    const note = reqs.length ? `${met} of ${reqs.length} most-needed skills at target level` : "No skill targets in the catalogue";
    return { id: g.id, title: g.name, progress, note: skipped ? `${note} · ${skipped} left out (excluded subject)` : note };
  });
}

export async function goalOptions() {
  const cat = await catalogue();
  return [...cat.goals.values()].map((g) => ({ id: g.id, name: g.name })).sort((a, b) => a.name.localeCompare(b.name));
}

export { courseTitle };

/* ------------------------------------------------------------------ resume */

interface SessionRow { session_id: string; status: string; created_at: string; items_served: number }

/** DASH-002 / AC01: recent quiz sessions and the next study block Buddy scheduled. No other activity is recorded. */
export async function resume(studentId: string, now = new Date()): Promise<ResumeItem[]> {
  const sid = encodeURIComponent(studentId);
  const [record, cat, occ] = await Promise.all([
    gateway<{ sessions?: SessionRow[] }>("GET", `/assessment/students/${sid}`),
    catalogue(),
    events(studentId, now, new Date(now.getTime() + 7 * DAY)).catch(() => [] as Occurrence[]),
  ]);
  const recent = [...(record.sessions ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 12);
  const items: ResumeItem[] = [];
  // Retakes of one topic look like the same card, so only the newest attempt of each topic is offered.
  const topics = new Set<string>();
  for (const s of recent) {
    if (topics.size === 3) break;
    const stored = await gateway<{ skill: string; attempts: { score: number }[]; result?: { actual_score?: number; items_served?: number } | null }>(
      "GET", `/assessment/students/${sid}/sessions/${encodeURIComponent(s.session_id)}`).catch(() => null);
    if (!stored || topics.has(stored.skill)) continue;
    topics.add(stored.skill);
    const served = stored.result?.items_served ?? stored.attempts.length;
    const score = served ? Math.round(((stored.result?.actual_score ?? stored.attempts.reduce((a, x) => a + x.score, 0)) / served) * 100) : 0;
    items.push({
      id: s.session_id, kind: "quiz", context: `Quiz · ${shortDate(new Date(s.created_at))}`,
      title: cat.skills.get(stored.skill)?.name ?? readableSkill(stored.skill),
      progress: score, progressLabel: `${score}%`,
      action: s.status === "open" ? "Continue quiz" : "See result",
      href: `${ROUTES.workbook}?tab=quizzes&open=${s.session_id}`,
    });
  }
  const block = occ.find((o) => o.type === "STUDY_BLOCK" && o.status !== "DONE" && o.until > now);
  if (block) {
    items.push({
      id: block.event_id, kind: "skill", context: `Study block · ${shortDate(block.at)}, ${clock(block.at)}`, title: block.title,
      meta: `${Math.round((block.until.getTime() - block.at.getTime()) / 60000)} min, planned by Polaris`, action: "Open timeline", href: ROUTES.timeline,
    });
  }
  return items;
}
