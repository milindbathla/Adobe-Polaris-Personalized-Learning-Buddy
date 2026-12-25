import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { goalPlan } from "@/server/backend/projections/roadmap";
import { requireStudent } from "@/server/backend/session";

/** R01/R02: the goal plan (terms and courses, plus the fortnight's study items under the skills they close). */
export function GET() {
  return handle(async () => {
    const plan = await goalPlan(await requireStudent());
    if (!plan) throw new BackendError(404, "NO_PLAN", "The planner hasn't made a plan for you yet.");
    return plan;
  });
}
