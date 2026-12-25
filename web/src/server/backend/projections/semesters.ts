/** The Plan screen's semester cards: finished semesters from the academic record, this semester from the
 *  registration, later ones from the planner. Class times come from the published course offerings (this academic year
 *  only). Nothing is made up: what the sources do not hold is left empty. */
import { promises as fs } from "node:fs";
import path from "node:path";
import type { PlanCard, PlanSemester, SemesterPlan } from "@/features/roadmap/types";
import { catalogue, readableSkill } from "../catalogue";
import { gateway } from "../client";
import { currentPlan, semesterNumber, type PlanTerm } from "../profile";
import { semesterWindow } from "@/lib/term-dates";
import { events } from "../calendar";
import { cleanTopics } from "../topics";
import { plainLines } from "./roadmap";

export interface AcademicRecord {
  current_term: string; cpi: number | null;
  current: { code: string; credits: number }[];
  completed: { code: string; grade: string; term: string; credits: number }[];
}
interface Meeting { day: string; start: string; end: string }
/** `credits`: lecture, tutorial and practical hours a week. Tutorials and labs are listed once per section, so only
 *  the lecture times are one student's own. */
interface Offering { code: string; mode?: string; credits?: { L?: number; T?: number; P?: number }; meetings: { lecture?: Meeting[] } }

const ELECTIVE_SLOTS = new Set(["DE", "OE", "HSS", "SO", "ESO"]);
const MONTHS: Record<string, string> = { ODD: "Jul to Dec", EVEN: "Jan to May", SUMMER: "May to Jul" };
const DAY = 86_400_000, WEEK = 7 * DAY;
const dm = (d: Date) => d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
const when = (term: string) => { const [y, half] = term.split("-"); return `${MONTHS[half] ?? ""} ${y}`.trim(); };
/** Position of a regular term, so that neighbours differ by one. */
const order = (term: string) => { const [y, half] = term.split("-"); return Number(y) * 2 + (half === "ODD" ? 1 : 0); };

/** The term of an earlier semester, counted back from the current one (summers are not counted). */
export const termOf = (currentTerm: string, currentNumber: number, n: number) => {
  const k = order(currentTerm) - (currentNumber - n);
  return `${Math.floor(k / 2)}-${k % 2 ? "ODD" : "EVEN"}`;
};

async function readJson<T>(...parts: string[]): Promise<T | null> {
  try { return JSON.parse(await fs.readFile(path.resolve(process.cwd(), "..", "data", "kb", ...parts), "utf8")) as T; } catch { return null; }
}

async function offeringFiles() {
  const files = ["offerings_2026-27-I.json", "offerings_2026-27-II.json"];
  const read = await Promise.all(files.map((f) => readJson<{ alias: string; offerings?: Offering[]; courses?: Offering[] }>("offerings", f)));
  return read.flatMap((d) => (d ? [{ term: d.alias, list: d.offerings ?? d.courses ?? [] }] : []));
}

/** Offerings by planner term ("2026-ODD"). Missing files just mean "time to be set". */
async function offerings() {
  return new Map((await offeringFiles()).map((f) => [f.term, new Map(f.list.map((o) => [o.code, o]))]));
}

const lectures = (o?: Offering) => (o?.meetings.lecture ?? []).map((m) => ({ day: m.day, start: m.start, end: m.end }));

/** Every section of a course in a term that has lecture times, and which half of the semester it runs in ("" = all). */
export async function lectureSections(term: string) {
  const list = (await offeringFiles()).find((f) => f.term === term)?.list ?? [];
  return (code: string) => list.filter((o) => o.code === code && o.meetings.lecture?.length)
    .map((o) => ({ half: /FIRST/.test(o.mode ?? "") ? "first" : /SECOND/.test(o.mode ?? "") ? "second" : "", meetings: lectures(o) }));
}

export async function offeringTimes(term: string, code: string) {
  return lectures((await offerings()).get(term)?.get(code));
}

export async function courseTopics(code: string) {
  const r = await gateway<{ topics: string[] }>("GET", `/assessment/courses/${encodeURIComponent(code)}`).catch(() => null);
  return cleanTopics(r?.topics ?? []);
}

export async function semesterPlan(studentId: string, now = new Date()): Promise<SemesterPlan | null> {
  const record = await currentPlan(studentId);
  if (!record) return null;
  const sid = encodeURIComponent(studentId);
  const [cat, academic, student, times, rules] = await Promise.all([
    catalogue(),
    gateway<AcademicRecord>("GET", `/recommendation/students/${sid}/record`),
    gateway<{ summary: { year_of_study: number | null; goals: { goal_id: string; name: string }[] } }>("GET", `/assessment/students/${sid}`),
    offerings(),
    readJson<{ parameters?: Record<string, number>; vocabulary?: { parameters?: Record<string, number> } }>("rules", "ug_rulebook.compiled.json"),
  ]);
  const params = rules?.parameters ?? rules?.vocabulary?.parameters ?? {};
  // The usual limit, without the overload a high CPI allows (the user's instruction).
  const maxCredits = params.max_credits ?? 65;

  const currentTerm = academic.current_term;
  const planned = record.plan.semester_plan.terms;
  const currentNumber = semesterNumber(student.summary.year_of_study ?? null, currentTerm) ?? 1;
  const numberOf = (term: string) => currentNumber + order(term) - order(currentTerm);

  const card = (term: string, code: string, credits: number, extra: Partial<PlanCard> = {}): PlanCard => {
    const offering = times.get(term)?.get(code);
    const h = offering?.credits;
    return {
      id: `${term}:${code}`, code, title: cat.courses.get(code)?.title ?? code, credits, elective: false,
      meetings: lectures(offering),
      weeklyHours: (h?.L ?? 0) + (h?.T ?? 0) + (h?.P ?? 0),
      ...extra,
    };
  };

  /** Why a planned course is there, in words. */
  const reasons = (c: PlanTerm["courses"][number]) => ({
    slot: c.slot, elective: ELECTIVE_SLOTS.has(c.slot),
    why: plainLines(cat, [c.why])[0],
    builds: c.reason_trace?.gap_skill ? cat.skills.get(c.reason_trace.gap_skill)?.name : undefined,
  });

  const semesters: PlanSemester[] = [];
  // Summer courses are shown with the regular term before them.
  const past = new Map<number, { term: string; cards: PlanCard[] }>();
  for (const c of academic.completed) {
    const term = c.term.replace("SUMMER", "EVEN");
    const n = numberOf(term);
    if (n < 1 || n >= currentNumber) continue;
    const entry = past.get(n) ?? { term, cards: [] };
    entry.cards.push(card(term, c.code, c.credits, { grade: c.grade }));
    past.set(n, entry);
  }
  for (const [n, p] of [...past].sort((a, b) => a[0] - b[0])) {
    semesters.push({ number: n, term: p.term, when: when(p.term), state: "completed", percent: 100, courses: p.cards, open: [] });
  }

  const open = (t: PlanTerm) => t.open_courses.map((o) => ({
    id: `${t.term}:${o.resource_id}`, title: plainLines(cat, [o.resource_id])[0], credits: o.credits, why: plainLines(cat, [o.why])[0],
  }));

  const here = planned.find((t) => t.term === currentTerm);
  const range = (term: string) => { const w = semesterWindow(term); return w ? `${dm(w.start)} to ${dm(w.end)} ${w.end.getFullYear()}` : undefined; };
  // Week N of M and the share done come from the one term-dates table; a term it does not list has neither.
  const win = semesterWindow(currentTerm, now);
  const ended = !!win && now > win.end;
  const week = ended ? "Semester ended" : win && now >= win.start ? `Week ${Math.floor((now.getTime() - win.start.getTime()) / WEEK) + 1} of ${Math.ceil((win.end.getTime() - win.start.getTime() + DAY) / WEEK)}` : undefined;
  const blocks = win ? (await events(studentId, win.start, new Date(win.end.getTime() + DAY)).catch(() => [])).filter((o) => o.type === "STUDY_BLOCK" && o.at <= now) : [];
  const minutes = (xs: typeof blocks) => xs.reduce((a, o) => a + (o.until.getTime() - o.at.getTime()) / 60000, 0);
  // as the Progress page: minutes done over minutes scheduled so far; null until something was due
  const studyDone = blocks.length ? Math.round((minutes(blocks.filter((o) => o.status === "DONE")) / minutes(blocks)) * 100) : null;
  // Until something is registered, this semester shows what the plan holds for it.
  const unregistered = !academic.current.length && !!here?.courses.length;
  semesters.push({
    unregistered: unregistered || undefined,
    number: currentNumber, term: currentTerm, when: when(currentTerm), range: range(currentTerm), state: "now", percent: 0, studyDone, week, here: !ended || undefined,
    open: here ? open(here) : [],
    courses: await Promise.all((unregistered ? here!.courses : academic.current).map(async (c) => {
      const inPlan = here?.courses.find((x) => x.code === c.code);
      return card(currentTerm, c.code, c.credits, { ...(inPlan ? reasons(inPlan) : {}), topics: await courseTopics(c.code) });
    })),
  });

  // The plan can lag behind a registration (it is kept when it cannot be rebuilt): a course registered now is not
  // also shown later.
  const registeredNow = new Set(academic.current.map((c) => c.code));
  let upcoming = ended; // between terms, "you are here" moves to the next one
  for (const term of planned) {
    if (order(term.term) <= order(currentTerm)) continue;
    const next = semesterWindow(term.term);
    const starts = upcoming && next ? `Starts ${dm(next.start)} ${next.start.getFullYear()}` : undefined;
    semesters.push({
      here: upcoming || undefined, week: starts,
      number: numberOf(term.term), term: term.term, when: when(term.term), range: range(term.term), state: "suggested", percent: 0,
      courses: term.courses.filter((c) => !registeredNow.has(c.code)).map((c) => card(term.term, c.code, c.credits, reasons(c))), open: open(term),
    });
    upcoming = false;
  }

  const missing = Array.from({ length: currentNumber - 1 }, (_, i) => i + 1).filter((n) => !past.has(n));
  return {
    goal: student.summary.goals.map((g) => g.name).join(" · ") || "No goal set",
    currentTerm, maxCredits,
    goalSkills: [...new Set(student.summary.goals.flatMap((g) => cat.goals.get(g.goal_id)?.requirements.filter((r) => r.essential).map((r) => cat.skills.get(r.skill_id)?.name ?? readableSkill(r.skill_id)) ?? []))],
    missing, missingWhen: missing.map((n) => when(termOf(currentTerm, currentNumber, n))),
    semesters,
  };
}
