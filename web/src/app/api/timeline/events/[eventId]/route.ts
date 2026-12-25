import { BackendError } from "@/server/backend/client";
import { handle, isoWithZone, readBody, str } from "@/server/backend/http";
import { currentVersion, deleteEvent, markEventDone, moveEvent, renameEvent } from "@/server/backend/projections/timeline";
import { requireStudent } from "@/server/backend/session";

/** TL04: move one of the student's events, or mark it done, with an optimistic version check (409 on conflict).
 *  A moved study block becomes pinned: the planner keeps it where the student put it. The version may be omitted. */
export async function PATCH(request: Request, { params }: { params: Promise<{ eventId: string }> }) {
  return handle(async () => {
    const sid = await requireStudent();
    const { eventId } = await params;
    if (!/^[A-Za-z0-9_.:-]{1,120}$/.test(eventId)) throw new BackendError(422, "INVALID_ARGUMENTS", "eventId is malformed");
    const body = await readBody(request);
    // Screens that list an event without its version (dashboard deadlines, roadmap study items) send none: the
    // calendar's current version is used, so the check still guards against a concurrent change in between.
    const version = body.version === undefined ? await currentVersion(sid, eventId) : Number(body.version);
    if (!Number.isInteger(version) || version < 1) throw new BackendError(422, "INVALID_ARGUMENTS", "version is required");
    const action = str(body.action, "action", 10);
    if (action === "done") return markEventDone(sid, eventId, version);
    if (action === "rename") return renameEvent(sid, eventId, str(body.title, "title", 120), version);
    if (action === "delete") return deleteEvent(sid, eventId, version);
    if (action !== "move") throw new BackendError(422, "INVALID_ARGUMENTS", "action must be move, done, rename or delete");
    const start = isoWithZone(body.start, "start");
    const end = isoWithZone(body.end, "end");
    if (Date.parse(end) <= Date.parse(start)) throw new BackendError(422, "INVALID_ARGUMENTS", "The end must be after the start.");
    return moveEvent(sid, eventId, start, end, version);
  });
}
