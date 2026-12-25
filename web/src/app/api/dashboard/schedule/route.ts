import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { schedule } from "@/server/backend/projections/dashboard";
import { requireStudent } from "@/server/backend/session";

/** DASH-007/008 / CA01: calendar events (recurring ones expanded) and planner study blocks around `at` (default now). */
export function GET(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const at = new URL(request.url).searchParams.get("at");
    const when = at ? new Date(at) : new Date();
    if (Number.isNaN(when.getTime())) throw new BackendError(422, "INVALID_ARGUMENTS", "at must be an ISO date");
    return schedule(sid, when);
  });
}
