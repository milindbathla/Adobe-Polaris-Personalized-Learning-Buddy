/**
 * Progress for a month, a year or the whole degree (PROG-002 period switch). Everything is computed from stored
 * records, never sampled:
 *   - study time: saved study sessions (timer, logged, study blocks done; workbook service), plus calendar study
 *     blocks marked done before they were logged (counted once, by event id);
 *   - quizzes: finished assessment sessions with a result;
 *   - work: assignments and quizzes on the Workbook, notes written;
 *   - overall: the planner's academic record (credits done, current, still to fill), the plan's terms and the goals.
 */
import type { PeriodData, PeriodKind } from "@/features/progress/types";
import { events } from "../calendar";
import { catalogue, readableSkill } from "../catalogue";
import { gateway } from "../client";
import { currentPlan, programmeLabel, semesterNumber } from "../profile";
import { wb, type AssignmentRow, type StudyRow } from "../workbook";
import { goals as goalReadiness } from "./dashboard";

const DAY = 86_400_000;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

interface SessionRow { session_id: string; status: string; created_at: string }
interface StoredSession { result?: { actual_score?: number; items_served?: number } | null }
interface Record_ {
  programme_id: string; current_year: number; current_term: string; cpi: number | null;
  completed: { code: string; grade: string; term: string; credits: number }[]; completed_credits: number;
  current: { code: string; credits: number }[]; remaining_slot_credits: Record<string, number>;
}

const pad = (n: number) => String(n).padStart(2, "0");
const dayKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const monthKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
const termOf = (d: Date) => `${d.getFullYear()}-${d.getMonth() >= 6 ? "ODD" : "EVEN"}`;
const termLabel = (t: string) => { const [y, h] = t.split("-"); return `${h === "ODD" ? "Jul–Dec" : h === "EVEN" ? "Jan–May" : "Summer"} ${y}`; };
const GRADE_POINTS: Record<string, number> = { "A*": 10, A: 10, B: 8, C: 6, D: 4, E: 2, F: 0 };

export async function periodProgress(studentId: string, period: PeriodKind, now = new Date()): Promise<PeriodData> {
  const sid = encodeURIComponent(studentId);
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const start = period === "month" ? new Date(now.getFullYear(), now.getMonth(), 1)
    : period === "year" ? new Date(now.getFullYear(), 0, 1) : new Date(now.getFullYear() - 5, 0, 1);
  const end = period === "month" ? new Date(now.getFullYear(), now.getMonth() + 1, 1)
    : period === "year" ? new Date(now.getFullYear() + 1, 0, 1) : new Date(today.getTime() + DAY);

  const [cat, study, occ, record, work, notes, plan, rec] = await Promise.all([
    catalogue(),
    wb<{ sessions: StudyRow[] }>(studentId, "GET", "/study", undefined, { since: start.toISOString(), limit: 2000 }).catch(() => ({ sessions: [] as StudyRow[] })),
    events(studentId, start, end).catch(() => []),
    gateway<{ summary: { goals: { goal_id: string; name: string }[] }; sessions?: SessionRow[] }>("GET", `/assessment/students/${sid}`).catch(() => null),
    wb<{ assignments: AssignmentRow[] }>(studentId, "GET", "/assignments", undefined, { limit: 500 }).catch(() => ({ assignments: [] as AssignmentRow[] })),
    wb<{ notes: { created_at: string }[] }>(studentId, "GET", "/notes", undefined, { limit: 500 }).catch(() => ({ notes: [] as { created_at: string }[] })),
    currentPlan(studentId).catch(() => null),
    gateway<Record_>("GET", `/recommendation/students/${sid}/record`).catch(() => null),
  ]);
  const inRange = (d: Date) => d >= start && d < end;
  const courseName = (code: string | null) => (code ? cat.courses.get(code)?.title ?? code : "Other");

  // ---- study minutes: sessions, plus done study blocks that were never logged as a session
  const logged = new Set(study.sessions.map((s) => s.source_ref).filter(Boolean));
  const spans: { at: Date; minutes: number; course: string | null }[] = [
    ...study.sessions.filter((s) => s.minutes).map((s) => ({ at: new Date(s.started_at), minutes: s.minutes!, course: s.course_code })),
    ...occ.filter((o) => o.type === "STUDY_BLOCK" && o.status === "DONE" && !logged.has(o.event_id))
      .map((o) => ({ at: o.at, minutes: (o.until.getTime() - o.at.getTime()) / 60000, course: o.links.course_code ?? null })),
  ].filter((s) => inRange(s.at) && s.minutes >= 1);
  const minutesBy = (key: (d: Date) => string) => spans.reduce((m, s) => m.set(key(s.at), (m.get(key(s.at)) ?? 0) + s.minutes), new Map<string, number>());
  const byDay = minutesBy(dayKey);
  const byCourse = [...spans.reduce((m, s) => m.set(s.course ?? "", (m.get(s.course ?? "") ?? 0) + s.minutes), new Map<string, number>())]
    .sort((a, b) => b[1] - a[1]).slice(0, 6).map(([code, minutes]) => ({ code: code || "—", name: courseName(code || null), minutes: Math.round(minutes) }));
  const studiedDays = [...byDay.keys()].sort();
  let streak = 0;
  for (let d = byDay.has(dayKey(today)) ? today : new Date(today.getTime() - DAY); byDay.has(dayKey(d)); d = new Date(d.getTime() - DAY)) streak++;
  let best = 0;
  let run = 0;
  for (let d = new Date(start); d < end && d <= today; d = new Date(d.getTime() + DAY)) {
    run = byDay.has(dayKey(d)) ? run + 1 : 0;
    best = Math.max(best, run);
  }
  // the plan: every study block on the calendar in the period, past and coming
  const minutesOf = (o: { at: Date; until: Date }) => (o.until.getTime() - o.at.getTime()) / 60000;
  const blocksPlanned = occ.filter((o) => o.type === "STUDY_BLOCK" && inRange(o.at));
  const blocks = blocksPlanned.filter((o) => o.at <= now);
  const plannedMinutes = (xs: typeof blocksPlanned) => Math.round(xs.reduce((a, o) => a + minutesOf(o), 0));
  /** Share of the minutes scheduled so far that were done; null while nothing was due. */
  const completion = (xs: typeof blocksPlanned) => {
    const due = xs.filter((o) => o.at <= now);
    return due.length ? Math.round((plannedMinutes(due.filter((o) => o.status === "DONE")) / plannedMinutes(due)) * 100) : null;
  };

  // ---- quizzes in the period (finished sessions with a result), out of 10
  const finished = (record?.sessions ?? []).filter((s) => s.status === "finished" && inRange(new Date(s.created_at)))
    .sort((a, b) => a.created_at.localeCompare(b.created_at)).slice(-40);
  const scored = (await Promise.all(finished.map((s) =>
    gateway<StoredSession>("GET", `/assessment/students/${sid}/sessions/${encodeURIComponent(s.session_id)}`)
      .then((r) => (r.result?.items_served ? { at: new Date(s.created_at), score: Math.round(((r.result.actual_score ?? 0) / r.result.items_served) * 100) / 10 } : null))
      .catch(() => null)))).filter((x): x is { at: Date; score: number } => x !== null);
  const avg = (xs: number[]) => (xs.length ? Math.round((xs.reduce((a, b) => a + b, 0) / xs.length) * 10) / 10 : null);

  // ---- work on the Workbook in the period
  const saved = work.assignments.filter((a) => inRange(new Date(a.created_at)));

  const base: PeriodData = {
    period,
    label: period === "month" ? `${LONG[now.getMonth()]} ${now.getFullYear()}` : period === "year" ? String(now.getFullYear()) : "Since you started",
    study: {
      minutes: Math.round(spans.reduce((a, s) => a + s.minutes, 0)), plannedMinutes: plannedMinutes(blocksPlanned), blocksCreated: blocksPlanned.length, daysStudied: studiedDays.length, streak, bestStreak: best,
      byCourse, blocksDone: blocks.filter((b) => b.status === "DONE").length, blocksMissed: blocks.filter((b) => b.status === "MISSED").length,
    },
    quizzes: { count: scored.length, average: avg(scored.map((q) => q.score)) },
    work: {
      assignments: saved.filter((a) => a.kind === "assignment").length, other: saved.filter((a) => a.kind !== "assignment").length,
      notes: notes.notes.filter((n) => inRange(new Date(n.created_at))).length,
    },
  };

  if (period === "month") {
    const days = Array.from({ length: Math.round((end.getTime() - start.getTime()) / DAY) }, (_, i) => {
      const d = new Date(start.getFullYear(), start.getMonth(), i + 1);
      return { date: dayKey(d), day: i + 1, minutes: plannedMinutes(blocksPlanned.filter((o) => dayKey(o.at) === dayKey(d))),
        quizzes: scored.filter((q) => dayKey(q.at) === dayKey(d)).length };
    });
    // days a week with a block that works toward a goal or a skill
    const towardGoal = new Set(blocksPlanned.filter((o) => o.links.goal_ids.length || o.links.skill_ids.length).map((o) => dayKey(o.at)));
    const weeks: { label: string; days: number }[] = [];
    for (let i = 0; i < days.length; i += 7) {
      const slice = days.slice(i, i + 7);
      weeks.push({ label: `${slice[0].day}–${slice.at(-1)!.day}`, days: slice.filter((d) => towardGoal.has(d.date)).length });
    }
    return { ...base, month: { firstWeekday: (start.getDay() + 6) % 7, days, weeks } };
  }

  if (period === "year") {
    const byMonth = minutesBy(monthKey);
    return {
      ...base,
      year: {
        months: MONTHS.map((label, m) => {
          const key = `${now.getFullYear()}-${pad(m + 1)}`;
          const qs = scored.filter((q) => q.at.getMonth() === m).map((q) => q.score);
          return { key, label, minutes: Math.round(byMonth.get(key) ?? 0), quizAverage: avg(qs), quizzes: qs.length,
            days: studiedDays.filter((d) => d.startsWith(key)).length, completion: completion(blocksPlanned.filter((o) => o.at.getMonth() === m)),
            future: new Date(now.getFullYear(), m, 1) > today };
        }),
      },
    };
  }

  // ---- overall: the degree
  const byTerm = minutesBy(termOf);
  const terms = new Map<string, { credits: number; courses: number; points: number; graded: number }>();
  for (const c of rec?.completed ?? []) {
    const t = c.term || "earlier";
    const x = terms.get(t) ?? { credits: 0, courses: 0, points: 0, graded: 0 };
    x.credits += c.credits;
    x.courses += 1;
    if (c.grade in GRADE_POINTS) { x.points += GRADE_POINTS[c.grade] * c.credits; x.graded += c.credits; }
    terms.set(t, x);
  }
  const planned = (plan?.plan.semester_plan.terms ?? []).map((t) => ({ term: t.term, credits: t.total_credits, courses: t.courses.length }));
  const remaining = Object.values(rec?.remaining_slot_credits ?? {}).reduce((a, b) => a + b, 0);
  const currentCredits = (rec?.current ?? []).reduce((a, c) => a + c.credits, 0);
  const named = (record?.summary.goals ?? []).map((g) => ({ id: g.goal_id, name: g.name }));
  const goals = named.length ? await goalReadiness(studentId, named).catch(() => []) : [];
  // each skill the goals need, as the share of its target level reached (same sum as the Gaps tab)
  const gaps = named.length ? await gateway<{ gaps: { skill_id: string; target: number; current: number }[] }>("GET", `/recommendation/students/${sid}/gaps`).catch(() => null) : null;
  const skills = [...new Map(named.flatMap((g) => cat.goals.get(g.id)?.requirements ?? []).map((r) => {
    const g = gaps?.gaps.find((x) => x.skill_id === r.skill_id);
    return [r.skill_id, { name: cat.skills.get(r.skill_id)?.name ?? readableSkill(r.skill_id), value: g ? Math.min(100, Math.round((g.current / r.target_level) * 100)) : 100 }] as const;
  })).values()];
  return {
    ...base,
    overall: {
      programme: rec ? programmeLabel(rec.programme_id) : "",
      semester: rec ? semesterNumber(rec.current_year, rec.current_term) ?? 0 : 0,
      cpi: rec?.cpi ?? null,
      credits: { done: rec?.completed_credits ?? 0, current: currentCredits, remaining: Math.max(0, remaining - currentCredits) },
      terms: [
        ...[...terms].filter(([t]) => t !== "earlier").sort(([a], [b]) => a.localeCompare(b)).map(([term, x]) => ({
          term, label: termLabel(term), state: "done" as const, credits: x.credits, courses: x.courses,
          spi: x.graded ? Math.round((x.points / x.graded) * 10) / 10 : null, studyMinutes: Math.round(byTerm.get(term) ?? 0),
        })),
        ...(terms.has("earlier") ? [{ term: "earlier", label: "Earlier (assumed from template)", state: "done" as const, credits: terms.get("earlier")!.credits,
          courses: terms.get("earlier")!.courses, spi: null, studyMinutes: 0 }] : []),
        ...planned.map((p, i) => ({ term: p.term, label: termLabel(p.term), state: i === 0 && p.term === rec?.current_term ? "now" as const : "planned" as const,
          credits: p.credits, courses: p.courses, spi: null, studyMinutes: Math.round(byTerm.get(p.term) ?? 0) })),
      ],
      skills,
      goals: goals.map((g) => ({ title: g.title, progress: g.progress, note: g.note })),
      since: study.sessions.length ? study.sessions.at(-1)!.started_at : null,
    },
  };
}
