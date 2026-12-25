import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { semesterPlan } from "@/server/backend/projections/semesters";
import { requireStudent } from "@/server/backend/session";

/** The Plan screen: finished, current and planned semesters. */
export function GET() {
  return handle(async () => {
    const plan = await semesterPlan(await requireStudent());
    if (!plan) throw new BackendError(404, "NO_PLAN", "The planner hasn't made a plan for you yet.");
    return plan;
  });
}
