import { handle, readBody } from "@/server/backend/http";
import { attemptView, submitAttempt } from "@/server/backend/quizbook";
import { requireStudent } from "@/server/backend/session";

type Ctx = { params: Promise<{ quizId: string }> };

/** QUIZ-001: the quiz's validated questions (503 + retry while Buddy is still writing them). */
export async function GET(_: Request, { params }: Ctx) {
  return handle(async () => attemptView(await requireStudent(), (await params).quizId));
}

/** QUIZ-008/009: submit the answers; they are graded through a real session and sent to the planner. */
export async function POST(request: Request, { params }: Ctx) {
  return handle(async () => submitAttempt(await requireStudent(), (await params).quizId, await readBody(request)));
}
