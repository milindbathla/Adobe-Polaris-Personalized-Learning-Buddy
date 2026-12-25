import { BackendError, gateway } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

/** PROG-012: undo (or redo) a plan change: the given earlier version becomes current again, as a new version, after
 *  the recommender validates it against the student's current state (refused, with the reason, if it no longer fits). */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    if (!Number.isInteger(b.toVersion) || (b.toVersion as number) < 1) throw new BackendError(422, "INVALID_ARGUMENTS", "toVersion is required");
    return gateway("POST", `/recommendation/students/${encodeURIComponent(sid)}/revert`, { to_version: b.toVersion }, { timeoutMs: 120_000 });
  });
}
