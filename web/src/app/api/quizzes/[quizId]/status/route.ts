import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { quizStatus } from "@/server/backend/quizbook";
import { requireStudent } from "@/server/backend/session";

/** Whether a quiz's questions are ready; with ?start=1 the background job that writes them is started now, and with
 *  ?retry=1 (the student's "Try again") also after a job that wrote nothing. */
export async function GET(request: Request, { params }: { params: Promise<{ quizId: string }> }) {
  return handle(async () => {
    const { quizId } = await params;
    if (!/^(c-[A-Z0-9]{2,16}|t-[A-Z0-9]{2,16}|s-[a-z0-9_]{2,64}|a-[A-Za-z0-9_]{6,60}|sess-[a-z0-9]{6,40})$/.test(quizId)) throw new BackendError(404, "NOT_FOUND", "No such quiz.");
    const query = new URL(request.url).searchParams;
    return quizStatus(await requireStudent(), quizId, query.get("start") === "1", query.get("retry") === "1");
  });
}
