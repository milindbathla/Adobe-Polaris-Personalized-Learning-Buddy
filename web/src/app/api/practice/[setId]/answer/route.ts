import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { answerPractice } from "@/server/backend/practice";
import { requireStudent } from "@/server/backend/session";

const RESULTS = ["correct", "partial", "wrong", "skipped"];

/** Answer one question; a self-assessed one is answered first, then graded by the student. */
export function POST(request: Request, { params }: { params: Promise<{ setId: string }> }) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const seq = Number(b.seq);
    if (!Number.isInteger(seq) || seq < 1 || seq > 100) throw new BackendError(422, "INVALID_ARGUMENTS", "seq is invalid");
    const result = typeof b.result === "string" && RESULTS.includes(b.result) ? b.result : undefined;
    const answer = typeof b.answer === "string" ? b.answer.slice(0, 20000) : undefined;
    const seconds = Number.isFinite(Number(b.seconds)) ? Math.max(0, Math.min(Math.round(Number(b.seconds)), 86400)) : undefined;
    return answerPractice(sid, (await params).setId, { seq, answer, result, seconds });
  });
}
