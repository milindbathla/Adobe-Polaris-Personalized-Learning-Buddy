import { BackendError } from "@/server/backend/client";
import { handle, isoWithZone, readBody, str } from "@/server/backend/http";
import { createEvent, EVENT_KINDS, type NewEventKind } from "@/server/backend/projections/timeline";
import { requireStudent } from "@/server/backend/session";

/** TL03: the student adds their own event (career, campus or personal), relayed as a student-confirmed edit. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const body = await readBody(request);
    const kind = str(body.kind, "kind", 20) as NewEventKind;
    if (!EVENT_KINDS.includes(kind)) throw new BackendError(422, "INVALID_ARGUMENTS", `kind must be one of ${EVENT_KINDS.join(", ")}`);
    const start = isoWithZone(body.start, "start");
    const end = isoWithZone(body.end, "end");
    if (Date.parse(end) <= Date.parse(start)) throw new BackendError(422, "INVALID_ARGUMENTS", "The end must be after the start.");
    return createEvent(sid, { title: str(body.title, "title", 120), start, end, kind });
  }, 201);
}
