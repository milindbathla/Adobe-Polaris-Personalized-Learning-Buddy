import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { currentPlan } from "@/server/backend/profile";
import { planCommand } from "@/server/backend/projections/roadmap";
import { currentVersion, markEventDone, studyBlockOf } from "@/server/backend/projections/timeline";
import { requireStudent } from "@/server/backend/session";

const ACTIONS = ["done", "remove", "restore"] as const;
type Action = (typeof ACTIONS)[number];

/** R03/R04: mark a recommended study item done, remove it, or bring a removed one back (undo). The planner replans. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const body = await readBody(request);
    const action = str(body.action, "action", 20) as Action;
    const refId = str(body.refId, "refId", 120);
    if (!ACTIONS.includes(action)) throw new BackendError(422, "INVALID_ARGUMENTS", "action must be done, remove or restore");
    if (!/^[A-Za-z0-9_.:-]+$/.test(refId)) throw new BackendError(422, "INVALID_ARGUMENTS", "refId is malformed");
    let eventId: string | null | undefined;
    if (action !== "restore") {
      // Only items the planner actually recommended to this student can be acted on.
      const plan = await currentPlan(sid);
      const item = plan?.plan.weekly_plan?.items.find((i) => i.ref_id === refId);
      if (!item) {
        throw new BackendError(404, "NOT_IN_PLAN", "That item isn't in your current plan.");
      }
      // "Done" also marks the item's calendar block, which is what the plan reads to show Done.
      if (action === "done") eventId = item.event_id ?? (await studyBlockOf(sid, item.rec_id, item.scheduled_time));
    }
    if (eventId) await markEventDone(sid, eventId, await currentVersion(sid, eventId));
    return planCommand(sid, action, refId);
  });
}
