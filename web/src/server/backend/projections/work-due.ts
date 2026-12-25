import { wb, type AssignmentRow } from "../workbook";

/** The student's workbook work that has a due date (assignments, quizzes, projects). It is not on the calendar, so the
 *  Timeline and the dashboard schedule read it here. Empty when the workbook cannot be read. */
export async function workDue(studentId: string) {
  const r = await wb<{ assignments: AssignmentRow[] }>(studentId, "GET", "/assignments", undefined, { limit: 500 })
    .catch(() => ({ assignments: [] as AssignmentRow[] }));
  return r.assignments.filter((a) => a.due_at && a.status !== "cancelled").map((a) => ({
    id: a.assignment_id, kind: a.kind, title: a.title, courseCode: a.course_code, at: new Date(a.due_at!),
    done: a.status === "submitted" || a.status === "graded",
  }));
}
