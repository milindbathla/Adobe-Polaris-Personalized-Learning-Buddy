import { BackendError, gateway } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { goalOptions, goals } from "@/server/backend/projections/dashboard";
import { requireStudent } from "@/server/backend/session";

async function studentGoals(sid: string) {
  const r = await gateway<{ summary: { goals: { goal_id: string; name: string }[] } }>("GET", `/assessment/students/${encodeURIComponent(sid)}`);
  return (r.summary.goals ?? []).map((g) => ({ id: g.goal_id, name: g.name }));
}

/** GO01: the student's goal profiles and how close the essential skills are to target. */
export function GET() {
  return handle(async () => {
    const sid = await requireStudent();
    return goals(sid, await studentGoals(sid));
  });
}

/**
 * GO02 behind the original "Add a goal" box. The planner plans only towards goal profiles in the catalogue (there
 * are no free-text short-term goals), so the typed text must name one; it then becomes the primary goal and the
 * planner replans. Anything else is refused with the valid names.
 */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const body = await readBody(request);
    const title = str(body.title, "title", 120).toLowerCase();
    const targetDate = str(body.targetDate, "targetDate", 10);  // every goal has a deadline
    const options = await goalOptions();
    const match = options.find((g) => g.name.toLowerCase() === title) ?? options.find((g) => g.name.toLowerCase().includes(title));
    if (!match) {
      throw new BackendError(422, "UNKNOWN_GOAL", `Polaris can plan towards: ${options.map((g) => g.name).join(", ")}.`);
    }
    const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, "");
    await gateway("POST", `/recommendation/students/${encodeURIComponent(sid)}/goal`,
      { new_profile_ref: match.id, new_goal_id: `G_${match.id}_${stamp}`, target_date: targetDate });
    const [goal] = await goals(sid, [{ id: match.id, name: match.name }]);
    return goal;
  }, 201);
}
