import { BackendError, gateway } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

/** Exam prep is a short-term goal on a course's skills with the exam date as the deadline (D186). Both are required. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const course = str(b.courseCode, "A course", 12).toUpperCase();
    const date = str(b.targetDate, "An exam date", 10);
    if (!/^[A-Z]{2,5}\d{3}[A-Z]?$/.test(course)) throw new BackendError(422, "INVALID_ARGUMENTS", "Pick a course.");
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || date < new Date().toLocaleDateString("en-CA")) {
      throw new BackendError(422, "INVALID_ARGUMENTS", "Pick the exam date, from today onwards.");
    }
    return gateway("POST", `/recommendation/students/${encodeURIComponent(sid)}/goals/short`,
      { goal_id: `exam_prep_${course}_${date.replace(/-/g, "")}`, course_code: course, target_date: date }, { timeoutMs: 120_000 });
  }, 201);
}
