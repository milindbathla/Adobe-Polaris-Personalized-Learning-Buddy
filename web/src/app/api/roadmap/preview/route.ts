import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { planPreview } from "@/server/backend/projections/activity";
import { requireStudent } from "@/server/backend/session";

/** PROG-008 / ROAD-017: what a fresh plan from the current profile and signals would change (nothing is saved). */
export function GET() {
  return handle(async () => planPreview(await requireStudent(), false));
}

/** Commit it: the planner re-solves and validates, and the calendar is synced. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const body = await readBody(request);
    if (body.confirm !== true) throw new BackendError(422, "INVALID_ARGUMENTS", "Send {\"confirm\": true} to apply the new plan.");
    return planPreview(sid, true);
  });
}
