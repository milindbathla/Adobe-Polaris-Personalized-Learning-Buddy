import { BackendError } from "@/server/backend/client";
import { handle, isoWithZone, readBody } from "@/server/backend/http";
import { quizStatus, quizzes } from "@/server/backend/quizbook";
import { requireStudent } from "@/server/backend/session";
import { optId, wb } from "@/server/backend/workbook";

/** WORK-018 / Q09: practice quizzes for this term's courses, quizzes the buddy or the student added, and finished ones. */
export function GET() {
  return handle(async () => quizzes(await requireStudent()));
}

/** WORK-021 "+ New quiz": a quiz on the Quizzes tab for a course, always Mixed, now or due later. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const course = typeof b.courseCode === "string" && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(b.courseCode) ? b.courseCode : undefined;
    const skill = typeof b.skillId === "string" && /^(sk|nc|cs)_[a-z0-9_]{1,60}$/.test(b.skillId) ? b.skillId : undefined;
    if (!course && !skill) throw new BackendError(422, "INVALID_ARGUMENTS", "Pick a course or a skill.");
    const title = typeof b.title === "string" && b.title.trim() ? b.title.trim().slice(0, 200)
      : typeof b.topic === "string" && b.topic.trim() ? `Mixed: ${b.topic.trim().slice(0, 120)}`
      : `Mixed quiz · ${course ?? skill}`;
    const topic = typeof b.topic === "string" ? b.topic.trim().slice(0, 300) : "";
    const r = await wb<{ assignment_id: string }>(sid, "POST", "/assignments", {
      kind: "quiz", title, course_code: course, skill_id: skill, quiz_format: "mixed", topic: topic || undefined,
      due_at: b.dueAt ? isoWithZone(b.dueAt, "dueAt") : undefined, idem_key: optId(b.requestKey, "requestKey"),
    });
    const quizId = `a-${r.assignment_id}`;
    // start writing the questions now, in the background; the student is not kept waiting for the model
    const status = await quizStatus(sid, quizId, true).catch(() => ({ state: "idle" as const, ready: 0, total: 0 }));
    return { quizId, assignmentId: r.assignment_id, status };
  }, 201);
}
