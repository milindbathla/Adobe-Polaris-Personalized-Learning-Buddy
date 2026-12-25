import { handle } from "@/server/backend/http";
import { profile } from "@/server/backend/profile";
import { roadmap } from "@/server/backend/projections/dashboard";
import { requireStudent } from "@/server/backend/session";

/** DASH-016 / R01: the committed plan's terms (the first plan is created by the deterministic planner if missing). */
export function GET() {
  return handle(async () => {
    const sid = await requireStudent();
    const me = await profile(sid);
    return roadmap(sid, me.semester || null, me.goal.year || null, me.goal.title === "No goal set" ? [] : [me.goal.title]);
  });
}
