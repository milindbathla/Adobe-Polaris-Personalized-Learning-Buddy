import { BackendError } from "@/server/backend/client";
import { handle, isoWithZone, readBody, str } from "@/server/backend/http";
import { swapEvents } from "@/server/backend/projections/timeline";
import { requireStudent } from "@/server/backend/session";

/** TL04: two of the student's study blocks trade times. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const { moves } = await readBody(request);
    if (!Array.isArray(moves) || moves.length !== 2) throw new BackendError(422, "INVALID_ARGUMENTS", "moves must hold two blocks");
    return swapEvents(sid, moves.map((m) => ({
      eventId: str(m?.eventId, "eventId", 120), version: Number(m?.version),
      start: isoWithZone(m?.start, "start"), end: isoWithZone(m?.end, "end"),
    })));
  });
}
