import { ROUTES } from "@/lib/constants";
import { BackendError, gateway } from "@/server/backend/client";
import { handle, isoWithZone, readBody, str } from "@/server/backend/http";
import { exams } from "@/server/backend/projections/workbook";
import { requireStudent } from "@/server/backend/session";
import { optId, wb } from "@/server/backend/workbook";

/** A short-term goal in the plan (D129): added through Polaris, or by adding skills on Goals. */
interface PlanGoal { goal_id: string; target_date: string | null; skills: { name: string; target_level: number; level: number }[] }

const DAY = 86_400_000;
const HORIZON_DAYS = 45;

export interface ShortGoal {
  id: string;
  kind: "exam" | "own" | "skill";
  title: string;
  dueAt: string | null;
  /** exam: readiness from mastery; skill: how far its skills are to their targets (both 0-100); own: null (ticked off). */
  progress: number | null;
  note: string;
  href?: string;
}

/** Short-term goals: mid-sems, end-sems, exams and tests in the next weeks (from the calendar, with readiness), the
 *  plan's skill goals, and the student's own near-term goals. Career goals are not here: they are the Main goal. */
export async function GET() {
  return handle(async () => {
    const sid = await requireStudent();
    const now = Date.now();
    const [upcoming, own, plan] = await Promise.all([
      exams(sid).catch(() => []),
      wb<{ goals: { goal_id: string; title: string; due_at: string | null; course_code: string | null }[] }>(sid, "GET", "/short-goals")
        .catch(() => ({ goals: [] })),
      gateway<{ short_goals?: PlanGoal[] }>("GET", `/recommendation/students/${encodeURIComponent(sid)}/record`)
        .catch(() => ({ short_goals: [] })),
    ]);
    // Calendar days from today, not 24-hour spans: something due tonight is due today.
    const midnight = (t: number) => new Date(t).setHours(0, 0, 0, 0);
    const days = (iso: string) => Math.max(0, Math.round((midnight(Date.parse(iso)) - midnight(now)) / DAY));
    const due = (iso: string | null) => !iso ? "No due date" : Date.parse(iso) < now ? "Overdue" : days(iso) === 0 ? "Due today" : `Due in ${days(iso)} day${days(iso) === 1 ? "" : "s"}`;
    const skillGoals = (plan.short_goals ?? []).filter((g) => g.skills.length).map((g): ShortGoal => {
      const at = g.target_date && `${g.target_date}T23:59:00`; // the end of that day, server time
      const done = Math.round((100 * g.skills.reduce((sum, k) => sum + (k.target_level > 0 ? Math.min(1, k.level / k.target_level) : 1), 0)) / g.skills.length);
      const names = g.skills.map((k) => k.name);
      return {
        id: `skill:${g.goal_id}`, kind: "skill", dueAt: at, progress: done, href: ROUTES.roadmap,
        title: names.length > 2 ? `${names.slice(0, 2).join(", ")} + ${names.length - 2} more` : names.join(" and "),
        note: `${due(at)} · ${done}% of the way`,
      };
    });
    const items: ShortGoal[] = [
      ...skillGoals,
      ...upcoming.filter((e) => Date.parse(e.at) - now <= HORIZON_DAYS * DAY && Date.parse(e.at) >= now - DAY).map((e) => ({
        id: `exam:${e.id}`, kind: "exam" as const, title: e.courseCode !== "TERM" && !e.name.startsWith(e.courseCode) ? `${e.courseCode} · ${e.name}` : e.name,
        dueAt: e.at, progress: e.readiness,
        note: `${days(e.at) === 0 ? "Today" : `In ${days(e.at)} day${days(e.at) === 1 ? "" : "s"}`} · ${e.readiness}% ready`,
        href: `/workbook?tab=exams&open=${encodeURIComponent(e.id)}`,
      })),
      ...own.goals.map((g) => ({
        id: g.goal_id, kind: "own" as const, title: g.title, dueAt: g.due_at, progress: null,
        note: due(g.due_at),
      })),
    ];
    return items.sort((a, b) => (a.dueAt ? Date.parse(a.dueAt) : Infinity) - (b.dueAt ? Date.parse(b.dueAt) : Infinity));
  });
}

/** A short-term goal of the student's own (free text, with a due date). With goalId, that goal is edited. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const title = str(b.title, "title", 160);
    const dueAt = isoWithZone(b.dueAt, "dueAt"); // required: every goal has a deadline
    const goalId = optId(b.goalId, "goalId");
    let kept = false; // an edit may keep the date the goal already has, even a past one
    if (goalId) {
      const { goals } = await wb<{ goals: { goal_id: string; due_at: string | null }[] }>(sid, "GET", "/short-goals");
      const old = goals.find((g) => g.goal_id === goalId);
      if (!old) throw new BackendError(404, "NOT_FOUND", "That goal is no longer open.");
      kept = !!dueAt && !!old.due_at && Date.parse(old.due_at) === Date.parse(dueAt);
    }
    if (dueAt && !kept && !(Date.parse(dueAt) >= new Date().setHours(0, 0, 0, 0) && Date.parse(dueAt) <= Date.now() + 5 * 366 * DAY)) {
      throw new BackendError(422, "INVALID_ARGUMENTS", "Pick a due date between today and five years from now.");
    }
    return wb(sid, "POST", "/short-goals", { goal_id: goalId, title, due_at: dueAt });
  }, 201);
}
