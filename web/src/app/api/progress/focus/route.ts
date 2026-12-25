import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { quizStatus } from "@/server/backend/quizbook";
import { requireStudent } from "@/server/backend/session";
import { wb } from "@/server/backend/workbook";

/** PROG-010: "Add to plan" for a focus area: a practice quiz on that skill due in a week (its questions start being
 *  written now, in the background) and a short-term goal to work on it, both on the student's Workbook. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const skillId = str(b.skillId, "skillId", 80);
    if (!/^(sk|nc|cs)_[a-z0-9_]{1,70}$/.test(skillId)) throw new BackendError(422, "INVALID_ARGUMENTS", "skillId is invalid");
    const title = str(b.title, "title", 120);
    const due = new Date(Date.now() + 7 * 86_400_000).toISOString();
    const quiz = await wb<{ assignment_id: string }>(sid, "POST", "/assignments", { kind: "quiz", title: `Focus: ${title}`, skill_id: skillId, quiz_format: "mixed", due_at: due });
    await wb(sid, "POST", "/short-goals", { title: `Work on ${title}`, due_at: due }).catch(() => undefined);
    await quizStatus(sid, `a-${quiz.assignment_id}`, true).catch(() => undefined);
    return { quizId: `a-${quiz.assignment_id}` };
  }, 201);
}
