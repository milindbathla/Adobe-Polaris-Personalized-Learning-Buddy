import { BackendError, gateway } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, optId } from "@/server/backend/workbook";

/** "Generate a quiz": multiple-choice questions written from up to 30 notes, saved on the Quizzes tab. One model call
 *  (after scanning any PDF among them that was not read yet, hence the long timeout). */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    if (!Array.isArray(b.noteIds) || !b.noteIds.length || b.noteIds.length > 30) throw new BackendError(422, "INVALID_ARGUMENTS", "Choose between 1 and 30 notes.");
    const course = typeof b.courseCode === "string" && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(b.courseCode) ? b.courseCode : undefined;
    const r = await gateway<{ assignment_id: string; questions: number; notes: string[]; skipped: string[] }>(
      "POST", `/workbook/students/${encodeURIComponent(sid)}/note-quizzes`,
      { note_ids: b.noteIds.map((v) => id(v, "noteId")), title: str(b.title, "title", 200), course_code: course, idem_key: optId(b.requestKey, "requestKey"), actor: "student" },
      { timeoutMs: 420_000 });
    return { quizId: `a-${r.assignment_id}`, questions: r.questions, notes: r.notes.length, skipped: r.skipped };
  }, 201);
}
