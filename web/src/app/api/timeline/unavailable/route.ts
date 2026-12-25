import { BackendError } from "@/server/backend/client";
import { handle, isoWithZone, readBody, str } from "@/server/backend/http";
import { setBlockedDays } from "@/server/backend/projections/timeline";
import { requireStudent } from "@/server/backend/session";

/** TL03: days the student marks as not studying, and marks they take back. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const { add, remove } = await readBody(request);
    if (!Array.isArray(add) || !Array.isArray(remove) || add.length + remove.length > 60) {
      throw new BackendError(422, "INVALID_ARGUMENTS", "add and remove must be lists of at most 60 changes");
    }
    return setBlockedDays(sid, add.map((d) => ({ start: isoWithZone(d?.start, "start"), end: isoWithZone(d?.end, "end") })),
      remove.map((id) => str(id, "eventId", 120)));
  });
}
