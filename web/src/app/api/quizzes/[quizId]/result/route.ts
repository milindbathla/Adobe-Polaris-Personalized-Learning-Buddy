import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { notesResult, result } from "@/server/backend/quizbook";
import { requireStudent } from "@/server/backend/session";

/** WORK-022: a taken quiz's stored result. */
export async function GET(_: Request, { params }: { params: Promise<{ quizId: string }> }) {
  return handle(async () => {
    const { quizId } = await params;
    if (/^a-[A-Za-z0-9_]{6,60}$/.test(quizId)) return notesResult(await requireStudent(), quizId);
    if (!/^sess-[a-z0-9]{6,40}$/.test(quizId)) throw new BackendError(404, "NOT_FOUND", "No such quiz result.");
    return result(await requireStudent(), quizId);
  });
}
