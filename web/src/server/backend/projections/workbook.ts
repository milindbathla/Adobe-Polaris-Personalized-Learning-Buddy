/** Workbook projections (WORK-001, WORK-025..029) in the original screens' shapes. Notes and assignments have no
 *  backend store (their routes answer 501). Exam prep comes from the calendar's tests and exam periods. */
import type { ExamDetail, WorkbookCounts } from "@/features/workbook/types";
import { events, type Occurrence } from "../calendar";
import { catalogue, readableSkill } from "../catalogue";
import { gateway } from "../client";
import { wb, type AssignmentRow } from "../workbook";

const DAY = 86_400_000;
const TEST = /QUIZ|EXAM|MIDSEM|ENDSEM|TEST|VIVA/;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dm = (d: Date) => `${d.getDate()} ${MONTHS[d.getMonth()]}`;

interface Signal { skill: string; skill_name: string; p_mastery: number; n_attempts_total: number; band_correct?: Record<string, number> }
interface Gap { skill_id: string; target: number; current: number }
interface SessionRow { session_id: string; status: string; created_at: string }

/** Course and institute tests, competitive exams, exams the student added and tests the agent scheduled. */
const isExam = (o: Occurrence) =>
  (o.type === "COURSE" && TEST.test(o.subtype ?? "")) || (o.type === "ACADEMIC" && TEST.test(o.subtype ?? "")) ||
  o.type === "COMPETITIVE_EXAM" || o.type === "ASSESSMENT";

function duration(o: Occurrence) {
  const h = (o.until.getTime() - o.at.getTime()) / 3_600_000;
  return h >= 20 ? `${Math.round(h / 24)} days` : h >= 1 ? `${Math.round(h * 10) / 10} h` : `${Math.round(h * 60)} min`;
}

/**
 * Upcoming tests and exam periods (next six months), soonest first. Per exam: the skills its course builds stand in
 * for "topics" (strength from the mastery estimate, 1-5), readiness is the mean mastery of those skills, the plan is
 * the study blocks scheduled before it, and past evaluations are earlier quiz scores on the same skills. Rooms and
 * marks are not stored anywhere.
 */
export async function exams(studentId: string, now = new Date()): Promise<ExamDetail[]> {
  const sid = encodeURIComponent(studentId);
  const [occ, cat, signals, gaps, record] = await Promise.all([
    events(studentId, now, new Date(now.getTime() + 183 * DAY)),
    catalogue(),
    gateway<{ skills: Signal[] }>("GET", `/assessment/students/${sid}/signals`).catch(() => ({ skills: [] as Signal[] })),
    gateway<{ gaps: Gap[] }>("GET", `/recommendation/students/${sid}/gaps`).catch(() => ({ gaps: [] as Gap[] })),
    gateway<{ sessions?: SessionRow[] }>("GET", `/assessment/students/${sid}`).catch(() => ({ sessions: [] as SessionRow[] })),
  ]);
  const blocks = occ.filter((o) => o.type === "STUDY_BLOCK" && o.status !== "CANCELLED");
  const signal = new Map(signals.skills.map((s) => [s.skill, s]));
  const finished = (record.sessions ?? []).filter((s) => s.status === "finished").slice(-12);
  const past = await Promise.all(finished.map((s) =>
    gateway<{ skill: string; result?: { actual_score?: number; items_served?: number } | null }>("GET", `/assessment/students/${sid}/sessions/${encodeURIComponent(s.session_id)}`)
      .then((r) => ({ at: new Date(s.created_at), skill: r.skill, n: r.result?.items_served ?? 0, score: r.result?.actual_score ?? 0 })).catch(() => null)));
  const courseSkills = new Map<string, string[]>();
  for (const code of new Set(occ.filter(isExam).map((o) => o.links.course_code).filter((c): c is string => Boolean(c)))) {
    const r = await gateway<{ skills?: string[] }>("GET", `/assessment/courses/${encodeURIComponent(code)}`).catch(() => null);
    courseSkills.set(code, r?.skills ?? []);
  }
  // An exam period with no course stands for the whole term: the largest skill gaps.
  const termSkills = gaps.gaps.slice(0, 4).map((g) => g.skill_id);

  return occ.filter(isExam).map((o) => {
    const code = o.links.course_code;
    const skills = (code ? courseSkills.get(code) : termSkills)?.length ? (code ? courseSkills.get(code)! : termSkills) : termSkills;
    const topics = skills.map((id) => {
      const s = signal.get(id);
      const right = s?.band_correct ? Object.values(s.band_correct).reduce((a, b) => a + b, 0) : 0;
      return {
        name: s?.skill_name ?? cat.skills.get(id)?.name ?? readableSkill(id),
        strength: Math.min(5, Math.max(1, Math.round((s?.p_mastery ?? 0) * 5))),
        accuracy: s?.n_attempts_total ? Math.round((right / s.n_attempts_total) * 100) : 0,
        lastPractised: s?.n_attempts_total ? `${s.n_attempts_total} answers so far` : "Not practised yet",
      };
    });
    const readiness = skills.length
      ? Math.round((skills.reduce((a, id) => a + (signal.get(id)?.p_mastery ?? 0), 0) / skills.length) * 100) : 0;
    const before = blocks.filter((b) => b.at < o.at && b.at.getTime() > o.at.getTime() - 14 * DAY).slice(-3);
    const quizSkill = skills.find((id) => cat.skills.has(id));
    return {
      id: `${o.event_id}@${o.at.toISOString()}`,
      courseCode: code ?? "TERM",
      name: o.title.trim(),
      at: o.at.toISOString(),
      until: o.until.toISOString(),
      readiness,
      courseName: code ? cat.courses.get(code)?.title ?? code : "Whole term",
      room: "not listed",
      duration: duration(o),
      marks: null,
      syllabus: code ? `${skills.length} skills from the syllabus` : "Exam period",
      quizId: code ? `c-${code}` : quizSkill ? `s-${quizSkill}` : "",
      topics,
      plan: before.map((b) => ({ at: b.at.toISOString(), title: b.title, detail: `${Math.round((b.until.getTime() - b.at.getTime()) / 60000)} min study block` })),
      past: past.filter((p): p is NonNullable<typeof p> => Boolean(p && p.n && skills.includes(p.skill)))
        .slice(-5).map((p) => ({ label: dm(p.at), score: Math.round((p.score / p.n) * 100) / 10 })),
    };
  });
}

/** WORK-001: tab badges (notes, cards due, assignments due, quizzes, exams). */
export async function counts(studentId: string): Promise<WorkbookCounts> {
  const [list, record, notes, decks, work, folders] = await Promise.all([
    exams(studentId),
    gateway<{ sessions?: unknown[] }>("GET", `/assessment/students/${encodeURIComponent(studentId)}`).catch(() => null),
    wb<{ notes: { updated_at: string }[] }>(studentId, "GET", "/notes", undefined, { limit: 500 }).catch(() => null),
    wb<{ decks: { due: number }[] }>(studentId, "GET", "/decks").catch(() => null),
    wb<{ assignments: AssignmentRow[] }>(studentId, "GET", "/assignments", undefined, { limit: 500 }).catch(() => null),
    wb<{ folders: { updated_at: string }[] }>(studentId, "GET", "/folders").catch(() => null),
  ]);
  const open = (work?.assignments ?? []).filter((a) => a.status === "todo" || a.status === "in_progress");
  return {
    notes: notes ? notes.notes.length : null,
    noteFolders: folders ? folders.folders.length : null,
    notesUpdated: [...(notes?.notes ?? []), ...(folders?.folders ?? [])].map((x) => x.updated_at).sort().pop() ?? null,
    cardsDue: decks ? decks.decks.reduce((n, d) => n + d.due, 0) : null,
    assignmentsDue: work ? open.filter((a) => a.kind === "assignment").length : null,
    quizzes: (record?.sessions?.length ?? 0) + open.filter((a) => a.kind === "quiz").length,
    exams: list.length,
  };
}
