import { handle, readBody, str } from "@/server/backend/http";
import { memoryAction } from "@/server/backend/projections/activity";
import { requireStudent } from "@/server/backend/session";

/** Confirm, correct or remove one memory item (only the actions the item offers). */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const body = await readBody(request);
    return memoryAction(sid, str(body.action, "action", 20), str(body.ref, "ref", 120),
      typeof body.newValue === "string" ? body.newValue : undefined);
  });
}
