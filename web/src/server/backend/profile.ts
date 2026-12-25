/** Profile projection (P01). The backend has no profile endpoint and stores no names (synthetic students, no PII):
 *  the assessment engine's student summary is the closest owned record, and the plan supplies the current term. */
import type { User } from "@/types/core";
import { BackendError, gateway } from "./client";
import { goals as goalReadiness } from "./projections/dashboard";
import { termAt, weekOf } from "./term";

interface StudentSummary {
  student_id: string;
  programme: string;
  year_of_study: number | null;
  department: string | null;
  cpi: number | null;
  goals: { goal_id: string; name: string }[];
  current_courses: string[];
}

export interface PlanTerm {
  term: string;
  total_credits: number;
  courses: { code: string; slot: string; stream: string; why: string; credits: number;
    reason_trace?: { goal_id?: string | null; gap_skill?: string | null; rule_ids?: string[] } }[];
  open_courses: { resource_id: string; credit_transfer: boolean; stream: string; credits: number; why: string }[];
}

export interface WeeklyItem {
  rec_id: string; kind: string; ref_id: string; title: string; stream: string; week: string;
  scheduled_time: string; minutes: number; format: string; active: boolean;
  topic_ids: string[]; skill_ids: string[]; score: number; pinned: boolean; event_id: string | null;
  reason_trace: { goal_id?: string | null; gap_skill?: string | null; rule_ids?: string[] };
}

export interface PlanRecord {
  plan_version: number;
  created_at: string;
  trigger: string;
  active_goal_refs: string[];
  semester_plan: { terms: PlanTerm[]; solver_status: string; unmet_slot_credits: Record<string, number> };
  /** horizon_weeks: every week scheduled, to the goal's deadline; calendar_weeks: the near ones written into the
   *  calendar (absent on plans saved before it existed: then the whole horizon is in the calendar). */
  weekly_plan: { week: string; horizon_weeks: string[]; calendar_weeks?: string[]; items: WeeklyItem[]; unscheduled: string[] } | null;
}

/** The current plan; null when the student has none yet (the backend answers NOT_FOUND). */
export async function currentPlan(studentId: string): Promise<{ version: number; plan: PlanRecord } | null> {
  try {
    const r = await gateway<{ current_plan_version: number; plan: PlanRecord }>("GET",
      `/recommendation/students/${encodeURIComponent(studentId)}/plan`);
    return { version: r.current_plan_version, plan: r.plan };
  } catch (e) {
    if (e instanceof BackendError && e.status === 404) return null;
    throw e;
  }
}

/** "2027-EVEN" -> semester number within the programme, from the year of study. */
export function semesterNumber(year: number | null, term: string | null): number | null {
  if (!year || !term) return null;
  return (year - 1) * 2 + (term.endsWith("EVEN") ? 2 : 1);
}

/** Used while the backend cannot say how many terms a programme runs (every one in the knowledge base has eight). */
const PROGRAMME_TERMS = 8;

/** Programme.duration_terms from the catalogue; null when the backend does not offer it. */
let terms: { at: number; value: Promise<number | null> } | null = null;
export const programmeTerms = () => {
  // The programme's length never changes mid-session and the first read can take seconds: kept for an hour, shared.
  if (!terms || Date.now() - terms.at > 3_600_000) {
    terms = { at: Date.now(), value: gateway<{ duration_terms?: number }>("GET", "/recommendation/catalogue/programme").then((r) => r.duration_terms ?? null).catch(() => null) };
  }
  return terms.value;
};

/** P01 in the original UI's User shape. No names or emails are stored (synthetic students, no PII). */
export async function profile(studentId: string): Promise<User> {
  const sid = encodeURIComponent(studentId);
  const r = await gateway<{ summary: StudentSummary }>("GET", `/assessment/students/${sid}`);
  const s = r.summary;
  // No goal means no plan to read (the full plan is a large answer): the record names the term, and that is enough.
  const [plan, programmeLength] = await Promise.all([(s.goals ?? []).length ? currentPlan(studentId).catch(() => null) : null, programmeTerms()]);
  const terms = plan?.plan.semester_plan.terms ?? [];
  const current = terms.find((t) => t.courses.some((c) => c.reason_trace?.rule_ids?.includes("CURRENT_TERM_LOCK"))) ?? terms[0];
  // no plan yet (no goal): the academic record still says which term the student is in
  const term = current?.term ?? await gateway<{ current_term?: string }>("GET", `/recommendation/students/${sid}/record`)
    .then((x) => x.current_term ?? null).catch(() => null);
  const semester = semesterNumber(s.year_of_study ?? null, term) ?? 0;
  const now = new Date();
  const t = termAt(now);
  const goals = (s.goals ?? []).map((g) => ({ id: g.goal_id, name: g.name }));
  const readiness = goals.length ? await goalReadiness(studentId, goals).catch(() => []) : [];
  const last = terms.at(-1)?.term;
  const by = last ? termEndLabel(last) : "";
  return {
    studentId,
    name: `Student ${studentId}`,
    firstName: studentId,
    initials: studentId.slice(0, 2).toUpperCase(),
    // The demo sign-in address for this synthetic student (no real emails are stored).
    email: `${studentId.toLowerCase()}@demo.edu`,
    rollNumber: studentId,
    // The backend keeps no university for a student; the screens leave it out rather than show a stand-in.
    university: "",
    cpi: typeof s.cpi === "number" ? s.cpi : null,
    programme: programmeLabel(s.programme),
    semester,
    week: Math.max(1, weekOf(now, t)),
    totalWeeks: t.weeks,
    goal: {
      title: goals.map((g) => g.name).join(" · ") || "No goal set",
      by,
      year: s.year_of_study ?? 0,
      totalYears: Math.ceil(Math.max(programmeLength ?? PROGRAMME_TERMS, semester) / 2),
      percent: readiness.length ? Math.round(readiness.reduce((a, g) => a + g.progress, 0) / readiness.length) : 0,
    },
  };
}

const LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
/** "2028-EVEN" -> "May 2028" (the term's last month). */
export function termEndLabel(term: string) {
  const [y, half] = term.split("-");
  return `${LONG[half === "EVEN" ? 4 : half === "SUMMER" ? 6 : 11]} ${y}`;
}

/** "BTECH_CHE" -> "B.Tech · CHE". */
export function programmeLabel(code: string) {
  const [deg, dept] = code.split("_");
  const name: Record<string, string> = { BTECH: "B.Tech", BS: "BS", MTECH: "M.Tech", MSC: "M.Sc", DUAL: "Dual degree" };
  return dept ? `${name[deg] ?? deg} · ${dept}` : name[deg] ?? code;
}
