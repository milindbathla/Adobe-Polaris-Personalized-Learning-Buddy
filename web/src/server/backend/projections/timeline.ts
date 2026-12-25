/** Timeline projection (TL01-TL04): the student's calendar (classes, tests, study blocks, academic and campus
 *  events) and the planner's term placement of each course, in the Timeline's rows and items. Progress is real or
 *  absent: a study block is done only when the calendar says so, and a course has no progress the backend knows. */
import type { BlockedDays, TimelineGoal, TimelineItem, TimelineResponse, TimelineRow } from "@/features/timeline/types";
import { events, type Occurrence } from "../calendar";
import { catalogue, lectureUrl, readableSkill } from "../catalogue";
import { BackendError, gateway } from "../client";
import { currentPlan, semesterNumber } from "../profile";
import { termAt } from "../term";
import { termSpan } from "./roadmap";
import { wb } from "../workbook";
import { workDue } from "./work-due";

const DAY = 86_400_000;
/** Planned-ahead blocks of a skill further apart than this are separate bars. */
const AHEAD_GAP_DAYS = 10;
const SESSION = /LECTURE|LAB|TUTORIAL/;
const TEST = /QUIZ|EXAM|MIDSEM|ENDSEM|TEST|VIVA/;
/** What the student (or Buddy for them) added: shown in its own group, apart from academic and goal milestones. */
const PERSONAL = new Set(["MISC"]);
const EVENT_ROWS: Record<string, string> = {
  ACADEMIC: "Academic calendar", CAMPUS: "Campus", CAREER: "Career", COMPETITIVE_EXAM: "Competitive exams",
  ASSESSMENT: "Tests and exams", MISC: "Your events",
};
/** Who put a test on the calendar: the student (an exam they added) or the buddy / planner (a test it scheduled). */
const testKind = (o: Occurrence): "agent" | "student" => (o.created_by === "STUDENT" || o.source === "STUDENT" ? "student" : "agent");

interface Gap { skill_id: string; target: number; current: number; essential: boolean }
interface Signal { skill: string; p_mastery: number; n_attempts_total: number }

/** Local wall-clock ISO (no zone): the Timeline's math works in local calendar days. */
function local(d: Date) {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
/** Inclusive last day of an event that ends at `until` (an all-day or midnight end belongs to the day before). */
const lastDay = (o: Occurrence) => new Date(o.until.getTime() - 60_000);
/** The student may move their own one-off events and Buddy's study blocks; institute and course events are not theirs. */
const editable = (o: Occurrence) => !o.rrule && o.lock !== "HARD" && (o.created_by === "STUDENT" || o.type === "STUDY_BLOCK");
const occId = (o: Occurrence) => `${o.event_id}@${o.at.toISOString()}`;
/** All-day busy time that is the student's own (set here or told to Buddy): "not studying". */
const isBlocked = (o: Occurrence) => o.all_day && o.busy === "BUSY" && !o.rrule && !["ACADEMIC", "STUDY_BLOCK", "COURSE", "ASSESSMENT", "COMPETITIVE_EXAM"].includes(o.type);
/** The Sunday that ends an ISO week "2026-W50". */
function weekEnd(week: string) {
  const m = /^(\d{4})-W(\d{2})$/.exec(week);
  if (!m) return undefined;
  const jan4 = new Date(Number(m[1]), 0, 4);
  const monday = new Date(Number(m[1]), 0, 4 - ((jan4.getDay() + 6) % 7) + 7 * (Number(m[2]) - 1));
  return local(new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + 6)).slice(0, 10);
}
const clock = (d: Date) => d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

function eventFields(o: Occurrence) {
  // One-off events the student added (a personal one is HARD-locked for the planner, but it is theirs to change).
  const own = !o.rrule && o.created_by === "STUDENT" && ["MISC", "CAREER", "CAMPUS"].includes(o.type);
  return editable(o) || own ? { eventId: o.event_id, version: o.version, ...(own ? { own } : {}) } : {};
}

export async function timeline(studentId: string, now = new Date()): Promise<TimelineResponse> {
  const from = new Date(now.getTime() - 366 * DAY);
  const to = new Date(now.getTime() + 366 * DAY);
  const sid = encodeURIComponent(studentId);
  const [occ, cat, plan, student, gaps, signals, due, record] = await Promise.all([
    events(studentId, from, to),
    catalogue(),
    currentPlan(studentId).catch(() => null),
    gateway<{ summary: { year_of_study: number | null; goals?: { goal_id: string; name: string }[] } }>("GET", `/assessment/students/${sid}`).catch(() => null),
    gateway<{ gaps: Gap[] }>("GET", `/recommendation/students/${sid}/gaps`).catch(() => ({ gaps: [] as Gap[] })),
    gateway<{ skills: Signal[] }>("GET", `/assessment/students/${sid}/signals`).catch(() => ({ skills: [] as Signal[] })),
    workDue(studentId),
    gateway<{ short_goals?: { goal_id: string; skills: { name: string }[] }[] }>("GET", `/recommendation/students/${sid}/record`)
      .catch(() => ({ short_goals: [] })),
  ]);
  const rows = new Map<string, TimelineRow>();
  const items: TimelineItem[] = [];
  const skillName = (id: string) => cat.skills.get(id)?.name ?? readableSkill(id);
  const courseRow = (code: string, subtitle: string) => {
    const id = `course:${code}`;
    if (!rows.has(id)) rows.set(id, { id, group: "courses", courseCode: code, name: cat.courses.get(code)?.title ?? code, subtitle });
    return id;
  };

  // Courses: the planner's term placement as a bar per course.
  const terms = plan?.plan.semester_plan.terms ?? [];
  const firstSemester = semesterNumber(student?.summary.year_of_study ?? null, terms[0]?.term ?? null) ?? 1;
  terms.forEach((t, i) => {
    const span = termSpan(t.term);
    for (const c of t.courses) {
      const when = c.reason_trace?.rule_ids?.includes("CURRENT_TERM_LOCK") ? "current" : "planned";
      const rowId = courseRow(c.code, `${c.slot} · ${c.credits} credits · ${when}, Semester ${firstSemester + i}`);
      items.push({
        id: `plan:${t.term}:${c.code}`, rowId, type: "topic", label: `Semester ${firstSemester + i} (${when})`,
        start: local(span.start), end: local(new Date(span.end.getTime() - DAY)), progress: 0,
        contents: [{ title: c.why, meta: c.slot, done: false }],
        buddyTip: c.why,
      });
    }
  });

  // Course-linked calendar events: classes (week view) and tests (markers).
  for (const o of occ.filter((x) => x.type === "COURSE" && x.links.course_code)) {
    const rowId = courseRow(o.links.course_code!, "On your calendar");
    const isTest = TEST.test(o.subtype ?? "");
    if (!isTest && !SESSION.test(o.subtype ?? "")) continue;
    items.push({
      ...(isTest ? { test: "course" as const } : {}),
      id: occId(o), rowId, type: isTest ? "marker" : "session", label: o.title,
      start: local(o.at), end: isTest ? undefined : local(o.until), progress: o.status === "DONE" ? 100 : 0,
      contents: [{ title: `${clock(o.at)} to ${clock(o.until)}`, meta: (o.subtype ?? "").replace(/_/g, " ").toLowerCase(), done: o.status === "DONE" }],
      ...eventFields(o),
    });
  }

  // Skills: study blocks grouped by the skill they work on; one bar per skill across its blocks.
  const blocks = new Map<string, Occurrence[]>();
  for (const o of occ.filter((x) => x.type === "STUDY_BLOCK")) {
    const skill = o.links.skill_ids[0] ?? "other";
    blocks.set(skill, [...(blocks.get(skill) ?? []), o]);
  }
  for (const [skill, list] of blocks) {
    const gap = gaps.gaps.find((g) => g.skill_id === skill);
    const rowId = `skill:${skill}`;
    const done = list.filter((o) => o.status === "DONE").length;
    // The row's figure is the one Progress shows for this skill; the bar below it counts study blocks.
    const tested = signals.skills.find((s) => s.skill === skill && s.n_attempts_total > 0);
    const level = gap?.target ? Math.min(100, Math.round((gap.current / gap.target) * 100))
      : tested ? Math.round(tested.p_mastery * 100) : undefined;
    rows.set(rowId, {
      id: rowId, group: "skills", name: skill === "other" ? "Other study" : skillName(skill),
      subtitle: gap ? `Level ${gap.current} of ${gap.target}${gap.essential ? " · needed most" : ""}`
        : tested ? "From your quiz answers" : `${list.length} study blocks`,
      progress: level,
      goalId: list.flatMap((o) => o.links.goal_ids ?? [])[0],
    });
    items.push({
      id: `blocks:${skill}`, rowId, type: "topic", label: `${done} of ${list.length} study blocks done`,
      start: local(list[0].at), end: local(lastDay(list[list.length - 1])), progress: Math.round((done / list.length) * 100),
      contents: list.slice(0, 12).map((o) => ({ title: o.title, meta: o.at.toLocaleDateString("en-GB", { day: "numeric", month: "short" }), done: o.status === "DONE", url: lectureUrl(cat.lectures, o.links.ref_id, o.title) })),
      buddyTip: gap ? `Planned to close your ${skillName(skill)} gap (level ${gap.current} of ${gap.target}).` : undefined,
      blocks: list.filter((o) => o.status !== "DONE" && editable(o))
        .map((o) => ({ eventId: o.event_id, version: o.version, title: o.title, start: local(o.at), end: local(o.until) })),
    });
    for (const o of list) {
      items.push({
        id: occId(o), rowId, type: "session", label: o.title, start: local(o.at), end: local(o.until),
        progress: o.status === "DONE" ? 100 : 0,
        contents: [{ title: `${clock(o.at)} to ${clock(o.until)}`, meta: (o.subtype ?? "study").replace(/_/g, " ").toLowerCase(), done: o.status === "DONE", url: lectureUrl(cat.lectures, o.links.ref_id, o.title) }],
        ...eventFields(o), studyBlock: true, topicId: o.links.topic_ids?.[0],
      });
    }
  }

  // Later weeks of the schedule (to the goal's deadline): the plan's own outline, not on the calendar yet. Shown
  // read-only under the same skill rows; every replan places them again.
  const weekly = plan?.plan.weekly_plan;
  const near = new Set(weekly?.calendar_weeks ?? weekly?.horizon_weeks ?? []);
  const ahead = (weekly?.items ?? []).filter((it) => !it.pinned && !near.has(it.week));
  const aheadBySkill = new Map<string, typeof ahead>();
  for (const it of ahead) {
    const skill = it.skill_ids[0] ?? "other";
    aheadBySkill.set(skill, [...(aheadBySkill.get(skill) ?? []), it]);
  }
  for (const [skill, list] of aheadBySkill) {
    list.sort((a, b) => a.scheduled_time.localeCompare(b.scheduled_time));
    const rowId = `skill:${skill}`;
    if (!rows.has(rowId)) {
      const gap = gaps.gaps.find((g) => g.skill_id === skill);
      rows.set(rowId, {
        id: rowId, group: "skills", name: skill === "other" ? "Other study" : skillName(skill),
        subtitle: gap ? `Level ${gap.current} of ${gap.target}${gap.essential ? " · needed most" : ""}` : "Planned ahead",
        goalId: list[0].reason_trace?.goal_id ?? undefined,
      });
    }
    const at = (it: (typeof list)[number]) => new Date(it.scheduled_time);
    const until = (it: (typeof list)[number]) => new Date(at(it).getTime() + it.minutes * 60_000);
    // one bar per stretch of study: a skill studied in spring and again a year later is two bars, not one bar
    // across the whole year
    const runs: (typeof list)[] = [];
    for (const it of list) {
      const run = runs.at(-1);
      if (run && at(it).getTime() - until(run[run.length - 1]).getTime() <= AHEAD_GAP_DAYS * DAY) run.push(it);
      else runs.push([it]);
    }
    runs.forEach((run, n) => {
      const hours = Math.round(run.reduce((m, it) => m + it.minutes, 0) / 6) / 10;
      items.push({
        id: `ahead:${skill}:${n}`, rowId, type: "topic", provisional: true,
        label: `Planned ahead: ${run.length} study blocks (${hours} h)`,
        start: local(at(run[0])), end: local(new Date(until(run[run.length - 1]).getTime() - 60_000)), progress: 0,
        contents: run.slice(0, 12).map((it) => ({ title: it.title, meta: at(it).toLocaleDateString("en-GB", { day: "numeric", month: "short" }), done: false })),
        buddyTip: "An outline: these weeks go on your calendar as they come up, and move if your plan changes.",
      });
    });
    for (const it of list) {
      items.push({
        id: `ahead:${it.rec_id}:${it.week}`, rowId, type: "session", provisional: true, label: it.title,
        start: local(at(it)), end: local(until(it)), progress: 0,
        contents: [{ title: `${clock(at(it))} to ${clock(until(it))}`, meta: "planned ahead", done: false }],
        topicId: it.topic_ids[0],
      });
    }
  }

  // Academic, campus, career and exam events, and what the student added.
  const blocked: BlockedDays[] = occ.filter(isBlocked).map((o) => ({
    eventId: o.event_id, from: local(o.at).slice(0, 10), to: local(lastDay(o)).slice(0, 10), removable: o.type === "MISC",
  }));
  for (const o of occ.filter((x) => x.type !== "COURSE" && x.type !== "STUDY_BLOCK" && !isBlocked(x))) {
    const rowId = `events:${o.type}`;
    if (!rows.has(rowId)) rows.set(rowId, { id: rowId, group: PERSONAL.has(o.type) ? "personal" : "goalEvents", name: EVENT_ROWS[o.type] ?? o.type.toLowerCase(), subtitle: "From your calendar" });
    const multiDay = o.until.getTime() - o.at.getTime() > DAY / 2;
    items.push({
      ...(o.type === "ASSESSMENT" ? { test: testKind(o) } : o.type === "COMPETITIVE_EXAM" ? { test: "course" as const } : {}),
      id: occId(o), rowId, type: multiDay ? "event" : "marker", label: o.title.trim(),
      start: local(o.at), end: multiDay ? local(lastDay(o)) : undefined, progress: o.status === "DONE" ? 100 : 0,
      ...(multiDay ? {} : { until: local(o.until) }),
      contents: [{ title: (o.subtype ?? o.type).replace(/_/g, " ").toLowerCase(),
        meta: o.type === "ASSESSMENT" ? (testKind(o) === "agent" ? "scheduled by Polaris" : "added by you") : o.created_by === "STUDENT" ? "added by you" : o.source.replace(/_/g, " ").toLowerCase(), done: o.status === "DONE" }],
      ...eventFields(o),
    });
  }

  // Workbook work with a due date.
  for (const a of due.filter((x) => x.at >= from && x.at < to)) {
    const quiz = a.kind === "quiz";
    const rowId = quiz ? "due:quiz" : "due:assignment";
    if (!rows.has(rowId)) rows.set(rowId, { id: rowId, group: "personal", name: quiz ? "Quizzes due" : "Assignments due", subtitle: "From your workbook" });
    items.push({
      id: `work:${a.id}`, rowId, type: "marker", label: a.title, start: local(a.at), progress: a.done ? 100 : 0,
      contents: [{ title: `Due ${clock(a.at)}`, meta: a.courseCode ?? a.kind, done: a.done }],
    });
  }

  // Long-term: the student's main goals. Short-term: the plan's skill goals, named by their skills.
  const goals: TimelineGoal[] = [
    ...(student?.summary.goals ?? []).map((g) => ({ id: g.goal_id, name: g.name, term: "long" as const })),
    ...(record.short_goals ?? []).filter((g) => g.skills.length)
      .map((g) => ({ id: g.goal_id, name: g.skills.map((k) => k.name).join(", "), term: "short" as const })),
  ];
  const lastWeek = plan?.plan.weekly_plan?.horizon_weeks.at(-1);

  const order = { courses: 0, skills: 1, goalEvents: 2, personal: 3 };
  return {
    goals,
    blocked,
    planTo: lastWeek ? weekEnd(lastWeek) : undefined,
    rows: [...rows.values()].sort((a, b) => order[a.group] - order[b.group] || a.name.localeCompare(b.name)),
    items: items.sort((a, b) => a.start.localeCompare(b.start)),
  };
}

/* ------------------------------------------------------------------ edits (student-confirmed, TL03/TL04) */

const KINDS = { career: "CAREER", campus: "CAMPUS", personal: "MISC" } as const;
export type NewEventKind = keyof typeof KINDS;

async function userEdit(studentId: string, payload: Record<string, unknown>) {
  try {
    return await gateway<{ data?: { event_id?: string; version?: number } }>("POST",
      `/calendar/students/${encodeURIComponent(studentId)}/user-edit`, { payload });
  } catch (e) {
    if (e instanceof BackendError && e.code === "VERSION_MISMATCH") {
      throw new BackendError(409, e.code, "This event changed since you opened it. Reload and try again.");
    }
    throw e;
  }
}

export async function createEvent(studentId: string, e: { title: string; start: string; end: string; kind: NewEventKind }) {
  const r = await userEdit(studentId, { action: "CREATE", event_data: { type: KINDS[e.kind], title: e.title, start: e.start, end: e.end } });
  // a new busy event can sit on a planned study block: replan now, as a chat edit does
  return { eventId: r.data?.event_id ?? null, version: r.data?.version ?? null, replan: await replanAfterCalendarChange(studentId) };
}

export async function moveEvent(studentId: string, eventId: string, start: string, end: string, expectedVersion: number) {
  const r = await userEdit(studentId, { action: "MOVE", event_id: eventId, patch: { start, end }, expected_version: expectedVersion });
  return { eventId, version: r.data?.version ?? null, replan: await replanAfterCalendarChange(studentId) };
}

export async function markEventDone(studentId: string, eventId: string, expectedVersion: number) {
  const r = await userEdit(studentId, { action: "DONE", event_id: eventId, expected_version: expectedVersion });
  // a study block done is study time: saved once per block (source_ref), so Progress counts it with timer runs
  const hist = await gateway<{ active_events?: { event_id: string; type: string; start: string; end: string; links?: { course_code?: string | null } }[] }>(
    "GET", `/calendar/students/${encodeURIComponent(studentId)}/history`).catch(() => null);
  const ev = hist?.active_events?.find((e) => e.event_id === eventId);
  if (ev?.type === "STUDY_BLOCK") {
    const minutes = Math.round((Date.parse(ev.end) - Date.parse(ev.start)) / 60000);
    if (minutes >= 1 && minutes <= 720 && Date.parse(ev.start) <= Date.now()) {
      await wb(studentId, "POST", "/study", { kind: "calendar", source_ref: eventId, started_at: ev.start, minutes,
        course_code: ev.links?.course_code ?? undefined }).catch(() => undefined);
    }
  }
  return { eventId, version: r.data?.version ?? null };
}

/** Two study blocks trade times. One replan after both moves: a replan between them would rename the second. */
export async function swapEvents(studentId: string, moves: { eventId: string; version: number; start: string; end: string }[]) {
  for (const m of moves) {
    await userEdit(studentId, { action: "MOVE", event_id: m.eventId, patch: { start: m.start, end: m.end }, expected_version: m.version });
  }
  return { replan: await replanAfterCalendarChange(studentId) };
}

/** Marks days as not studying (the same all-day busy event Buddy writes when the student says they are away) and
 *  removes earlier marks, with one replan after all of them. */
export async function setBlockedDays(studentId: string, add: { start: string; end: string }[], remove: string[]) {
  for (const eventId of remove) {
    await userEdit(studentId, { action: "CANCEL", event_id: eventId, expected_version: await currentVersion(studentId, eventId) });
  }
  for (const days of add) {
    await userEdit(studentId, { action: "CREATE", event_data: {
      type: "MISC", subtype: "NOT_STUDYING", title: "Not studying", start: days.start, end: days.end,
      all_day: true, busy: "BUSY", lock: "FLEXIBLE",
    } });
  }
  return { replan: await replanAfterCalendarChange(studentId) };
}

export const EVENT_KINDS = Object.keys(KINDS) as NewEventKind[];

/** WORK-026: an exam the student adds. A HARD assessment event with its course and a week of preparation, so the
 *  planner lightens the week and schedules revision before it (it reads prep.lead_days and the HARD lock). */
export async function addExam(studentId: string, e: { title: string; start: string; end: string; courseCode?: string }) {
  const r = await userEdit(studentId, { action: "CREATE", event_data: {
    type: "ASSESSMENT", subtype: "EXAM", title: e.title, start: e.start, end: e.end, lock: "HARD",
    links: e.courseCode ? { course_code: e.courseCode } : {}, prep: { lead_days: 7, est_hours: 6 },
  } });
  return { eventId: r.data?.event_id ?? null, version: r.data?.version ?? null };
}

/** The event's current version on the calendar (404 when the student has no such active event). */
export async function currentVersion(studentId: string, eventId: string): Promise<number> {
  const r = await gateway<{ active_events?: { event_id: string; version: number }[] }>("GET",
    `/calendar/students/${encodeURIComponent(studentId)}/history`);
  const ev = (r.active_events ?? []).find((e) => e.event_id === eventId);
  if (!ev) throw new BackendError(404, "NOT_FOUND", "That event isn't on your calendar.");
  return ev.version;
}

const recOf = (eventId: string) => eventId.replace(/^evt_study_/, "").replace(/_v\d+$/, "");

/** The calendar block the planner made for a recommended item ("evt_study_<rec_id>_v<version>"). A replan can reuse
 *  the name for another item, so a block not yet done wins, the one at the item's own time first, newest version first.
 *  A done block counts only at that time. The Plan screen and "Mark as done" both pick with this. */
export function pickBlock(blocks: { event_id: string; start: string; status?: string }[], recId: string, at: string) {
  const mine = blocks.filter((b) => recOf(b.event_id) === recId)
    .sort((a, b) => b.event_id.localeCompare(a.event_id, undefined, { numeric: true }));
  const open = mine.filter((b) => b.status !== "DONE");
  const now = (b: { start: string }) => Date.parse(b.start) === Date.parse(at);
  return (open.find(now) ?? open[0] ?? mine.find(now))?.event_id;
}

export async function studyBlockOf(studentId: string, recId: string, at: string): Promise<string | null> {
  const r = await gateway<{ active_events?: { event_id: string; start: string; status?: string }[] }>("GET",
    `/calendar/students/${encodeURIComponent(studentId)}/history`);
  return pickBlock(r.active_events ?? [], recId, at) ?? null;
}

/* ------------------------------------------------------------------ P04: the student's own events */

export async function renameEvent(studentId: string, eventId: string, title: string, expectedVersion: number) {
  const r = await userEdit(studentId, { action: "UPDATE", event_id: eventId, patch: { title }, expected_version: expectedVersion });
  return { eventId, version: r.data?.version ?? null };
}

export async function deleteEvent(studentId: string, eventId: string, expectedVersion: number) {
  await userEdit(studentId, { action: "CANCEL", event_id: eventId, expected_version: expectedVersion });
  return { eventId, replan: await replanAfterCalendarChange(studentId) };
}

/* ------------------------------------------------------------------ the student's own class timetable */

/**
 * Class times are not in the KB (no slot-to-time data; D35), so the student enters their own. Each class is one
 * weekly repeating COURSE event (subtype LECTURE / TUTORIAL / LAB), BUSY and HARD-locked, until the term ends:
 * - the dashboard's Classes row counts these subtypes;
 * - the weekly scheduler subtracts busy time from study windows, so study blocks stop landing on classes;
 * - the semester planner is unaffected (it reads only the global kb.course.timetable_slot).
 * Written through the calendar's student edit path, so it is versioned, audited and emits calendar.changed.
 */
export const CLASS_KINDS = { lecture: "LECTURE", tutorial: "TUTORIAL", lab: "LAB" } as const;
export type ClassKind = keyof typeof CLASS_KINDS;
export const CLASS_DAYS = ["MO", "TU", "WE", "TH", "FR", "SA"] as const;
export type ClassDay = (typeof CLASS_DAYS)[number];

export interface ClassEntry {
  eventId: string; courseCode: string | null; title: string; kind: ClassKind;
  days: ClassDay[]; start: string; end: string; version: number;
}

interface RawEvent {
  event_id: string; type: string; subtype?: string | null; title: string; start: string; end: string;
  rrule?: string | null; version: number; status?: string; links?: { course_code?: string | null };
}

const KIND_OF: Record<string, ClassKind> = { LECTURE: "lecture", TUTORIAL: "tutorial", LAB: "lab" };
const hhmm = (iso: string) => {
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
};

/** The student's classes, and the current semester's planned courses to pick from. */
export async function listClasses(studentId: string) {
  const [hist, plan, cat] = await Promise.all([
    gateway<{ active_events?: RawEvent[] }>("GET", `/calendar/students/${encodeURIComponent(studentId)}/history`)
      .catch(() => ({ active_events: [] as RawEvent[] })),
    currentPlan(studentId).catch(() => null),
    catalogue(),
  ]);
  const classes: ClassEntry[] = (hist.active_events ?? [])
    // a removed class stays on the calendar as CANCELLED (bi-temporal), which the planner and dashboard ignore too
    .filter((e) => e.type === "COURSE" && e.subtype && KIND_OF[e.subtype] && e.status !== "CANCELLED")
    .map((e) => {
      const byday = /BYDAY=([A-Z,]+)/.exec(e.rrule ?? "")?.[1]?.split(",") ?? [];
      return { eventId: e.event_id, courseCode: e.links?.course_code ?? null, title: e.title, kind: KIND_OF[e.subtype!],
        days: byday.filter((d): d is ClassDay => (CLASS_DAYS as readonly string[]).includes(d)),
        start: hhmm(e.start), end: hhmm(e.end), version: e.version };
    })
    .sort((a, b) => (a.courseCode ?? "").localeCompare(b.courseCode ?? "") || a.start.localeCompare(b.start));
  const terms = plan?.plan.semester_plan.terms ?? [];
  const current = terms.find((t) => t.courses.some((c) => c.reason_trace?.rule_ids?.includes("CURRENT_TERM_LOCK"))) ?? terms[0];
  const courses = (current?.courses ?? []).map((c) => ({ code: c.code, title: cat.courses.get(c.code)?.title ?? c.code }));
  return { classes, courses };
}

/**
 * Adds one class. `firstStart` / `firstEnd` are the first session (browser time, with zone); the event repeats on
 * `days` every week until the term ends (termAt: ODD runs to December, EVEN to June).
 */
export async function addClass(studentId: string, c: { courseCode: string; kind: ClassKind; days: ClassDay[];
  firstStart: string; firstEnd: string }) {
  const until = new Date(termAt(new Date(c.firstStart)).end.getTime() - 86_400_000);
  const ymd = `${until.getFullYear()}${String(until.getMonth() + 1).padStart(2, "0")}${String(until.getDate()).padStart(2, "0")}`;
  const label = { lecture: "Lecture", tutorial: "Tutorial", lab: "Lab" }[c.kind];
  const r = await userEdit(studentId, { action: "CREATE", event_data: {
    type: "COURSE", subtype: CLASS_KINDS[c.kind], title: `${c.courseCode} · ${label}`, start: c.firstStart, end: c.firstEnd,
    rrule: `FREQ=WEEKLY;BYDAY=${c.days.join(",")};UNTIL=${ymd}`, busy: "BUSY", lock: "HARD",
    links: { course_code: c.courseCode },
  } });
  return { eventId: r.data?.event_id ?? null, version: r.data?.version ?? null, replan: await replanAfterCalendarChange(studentId) };
}

/** Removes a class time (CANCEL keeps it in the calendar's history, per the bi-temporal rule). It may be several
 *  events (the seeded classes are one per date); the plan is rebuilt once, after the last. */
export async function removeClasses(studentId: string, eventIds: string[]) {
  for (const eventId of eventIds) {
    await userEdit(studentId, { action: "CANCEL", event_id: eventId, expected_version: await currentVersion(studentId, eventId) });
  }
  return { eventIds, replan: await replanAfterCalendarChange(studentId) };
}

/**
 * Replans with event calendar.changed, as the orchestrator does after a chat edit (engines/adapters.py
 * calendar_changed), so study blocks move off a new class now rather than at some later replan. A failed replan
 * does not undo the class: the next replan picks it up.
 */
async function replanAfterCalendarChange(studentId: string) {
  try {
    const r = await gateway<{ plan_version?: number; committed?: boolean }>("POST",
      `/recommendation/students/${encodeURIComponent(studentId)}/replan`,
      { event: "calendar.changed", now: new Date().toISOString(), include_plan: false }, { timeoutMs: 120_000 });
    return { planVersion: r.plan_version ?? null, committed: r.committed ?? null };
  } catch (e) {
    // on a timeout the planner is still working; the screen says so rather than staying silent
    return e instanceof BackendError && e.code === "BACKEND_TIMEOUT" ? { planVersion: null, committed: null, pending: true } : null;
  }
}
