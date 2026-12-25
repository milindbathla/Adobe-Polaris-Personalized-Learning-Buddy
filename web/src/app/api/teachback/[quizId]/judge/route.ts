import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { teachbackJudge } from "@/server/backend/quizbook";
import { requireStudent } from "@/server/backend/session";

/** One answer judged by the assessment engine against the question's rubric and recorded as quiz evidence. */
export async function POST(request: Request, { params }: { params: Promise<{ quizId: string }> }) {
  return handle(async () => {
    const b = await readBody(request);
    const itemId = typeof b.itemId === "string" && /^[A-Za-z0-9_.:-]{1,80}$/.test(b.itemId) ? b.itemId : null;
    const answer = typeof b.answer === "string" ? b.answer.trim().slice(0, 4000) : "";
    if (!itemId || !answer) throw new BackendError(422, "INVALID_ARGUMENTS", "itemId and answer are required");
    const seconds = typeof b.responseTimeS === "number" ? b.responseTimeS : undefined;
    return teachbackJudge(await requireStudent(), (await params).quizId, itemId, answer, seconds);
  });
}
