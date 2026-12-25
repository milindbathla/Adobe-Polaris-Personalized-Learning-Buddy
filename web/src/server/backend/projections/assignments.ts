/** Assignments (WORK-012..017) in the Workbook board's shape, from student.assignment (kind assignment). */
import type { AssignmentDetail, AssignmentsData } from "@/features/workbook/types";
import type { Assignment, AssignmentStatus, Course } from "@/types/core";
import { catalogue } from "../catalogue";
import { currentPlan } from "../profile";
import { termAt, weekOf } from "../term";
import { wb, type AssignmentRow } from "../workbook";
import { practiceCourses } from "../practice";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dm = (d: Date) => `${d.getDate()} ${MONTHS[d.getMonth()]}`;
const DAY = 86_400_000;

function status(a: AssignmentRow, now: Date): AssignmentStatus {
  if (a.status === "graded") return "graded";
  if (a.status === "submitted") return "submitted";
  if (a.due_at && new Date(a.due_at) < now) return "late";
  return a.status === "in_progress" || a.deliverables.some((d) => d.done) ? "inProgress" : "notStarted";
}

export async function assignmentsData(sid: string, now = new Date()): Promise<AssignmentsData & { details: Record<string, AssignmentDetail & { description: string; addedBy: string; history: string[] }> }> {
  const [rows, cat, plan] = await Promise.all([
    wb<{ assignments: AssignmentRow[] }>(sid, "GET", "/assignments", undefined, { kind: "assignment", limit: 300 }),
    catalogue(),
    currentPlan(sid).catch(() => null),
  ]);
  const live = rows.assignments.filter((a) => a.status !== "cancelled");
  const term = termAt(now);
  const thisWeek = Math.max(1, weekOf(now, term));
  const planCourses = (plan?.plan.semester_plan.terms[0]?.courses ?? []).map((c) => c.code);
  const codes = [...new Set([...planCourses.slice(0, 5), ...(await practiceCourses(sid)), ...live.map((a) => a.course_code ?? "OTHER")])];
  const courses: Course[] = codes.map((code) => {
    const name = code === "OTHER" ? "Other" : cat.courses.get(code)?.title ?? code;
    return { code, name, shortName: name.split(" ").slice(0, 2).join(" ") };
  });
  const weekFor = (a: AssignmentRow) => Math.max(1, weekOf(new Date(a.due_at ?? a.created_at), term));
  const assignments: Assignment[] = live.map((a, i) => ({
    id: a.assignment_id,
    courseCode: a.course_code ?? "OTHER",
    week: weekFor(a),
    shortName: `A${live.length - i}`,
    title: a.title,
    dueAt: a.due_at ?? a.created_at,
    ...(a.due_at ? {} : { noDue: true }),
    ...(a.completed_at && (a.status === "submitted" || a.status === "graded") ? { submittedAt: a.completed_at } : {}),
    status: status(a, now),
    ...(a.score !== null ? { grade: `${Math.round(a.score * 100)}%` } : {}),
    deliverables: a.deliverables.map((d, k) => ({ id: String(k), text: d.name, done: d.done })),
  }));
  const used = new Set([thisWeek, ...assignments.map((a) => a.week)]);
  // only weeks that hold something (and this one), so a far-off or old due date never hides the others
  const weeks = [...used].sort((a, b) => a - b).map((n) => {
    const from = new Date(term.start.getTime() + (n - 1) * 7 * DAY);
    return { n, range: `${dm(from)} to ${dm(new Date(from.getTime() + 6 * DAY))}`, current: n === thisWeek };
  });
  const details = Object.fromEntries(live.map((a) => [a.assignment_id, {
    weight: "—", estimate: "—",
    scheduledFor: a.due_at ? dm(new Date(a.due_at)) : "Not scheduled",
    format: a.deliverables.length ? `${a.deliverables.length} deliverables` : "Free form",
    prerequisites: [], resources: [],
    description: a.description,
    addedBy: a.created_by === "agent" ? "Polaris" : a.created_by === "admin" ? "Admin" : "You",
    history: [],
  }]));
  return {
    weeks, courses: courses.filter((c) => c.code !== "OTHER" || live.some((a) => !a.course_code)),
    assignments,
    detail: { weight: "—", estimate: "—", scheduledFor: "—", format: "—", prerequisites: [], resources: [] },
    details,
  };
}
