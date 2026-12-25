import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb } from "@/server/backend/workbook";

/** Tick a short-term goal off (done), drop it, or reopen it. */
export async function PATCH(request: Request, { params }: { params: Promise<{ goalId: string }> }) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    if (b.status !== "done" && b.status !== "dropped" && b.status !== "open") throw new BackendError(422, "INVALID_ARGUMENTS", "status must be done, dropped or open");
    return wb(sid, "POST", `/short-goals/${id((await params).goalId, "goalId")}/status`, { status: b.status });
  });
}
