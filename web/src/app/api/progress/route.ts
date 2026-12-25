import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { progress } from "@/server/backend/projections/progress";
import { periodProgress } from "@/server/backend/projections/progress-period";
import { requireStudent } from "@/server/backend/session";

/** PR01-PR06: the semester view (default), or ?period=month|year|overall. */
export function GET(request: Request) {
  return handle(async () => {
    const period = new URL(request.url).searchParams.get("period");
    const sid = await requireStudent();
    if (!period || period === "semester") return progress(sid);
    if (period !== "month" && period !== "year" && period !== "overall") throw new BackendError(422, "INVALID_ARGUMENTS", "period must be month, semester, year or overall");
    return periodProgress(sid, period);
  });
}
