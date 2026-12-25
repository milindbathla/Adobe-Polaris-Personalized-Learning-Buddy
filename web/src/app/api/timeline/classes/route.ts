import { BackendError } from "@/server/backend/client";
import { handle, isoWithZone, readBody, str } from "@/server/backend/http";
import { addClass, CLASS_DAYS, CLASS_KINDS, listClasses, removeClasses, type ClassDay, type ClassKind } from "@/server/backend/projections/timeline";
import { requireStudent } from "@/server/backend/session";

/** The student's weekly class timetable (they enter it: the KB has no class times). */
export function GET() {
  return handle(async () => listClasses(await requireStudent()));
}

/** Body: courseCode, kind (lecture | tutorial | lab), days (MO..SA), firstStart, firstEnd (ISO with zone). */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const body = await readBody(request);
    const courseCode = str(body.courseCode, "courseCode", 20).toUpperCase();
    if (!/^[A-Z]{2,5}\d{2,4}[A-Z]?$/.test(courseCode)) throw new BackendError(422, "INVALID_ARGUMENTS", "Pick a course from the list.");
    const kind = str(body.kind, "kind", 12) as ClassKind;
    if (!(kind in CLASS_KINDS)) throw new BackendError(422, "INVALID_ARGUMENTS", "kind must be lecture, tutorial or lab.");
    const days = Array.isArray(body.days) ? [...new Set(body.days as unknown[])] : [];
    if (!days.length || !days.every((d): d is ClassDay => typeof d === "string" && (CLASS_DAYS as readonly string[]).includes(d))) {
      throw new BackendError(422, "INVALID_ARGUMENTS", "Pick at least one day, Monday to Saturday.");
    }
    const firstStart = isoWithZone(body.firstStart, "firstStart");
    const firstEnd = isoWithZone(body.firstEnd, "firstEnd");
    const minutes = (Date.parse(firstEnd) - Date.parse(firstStart)) / 60_000;
    if (!(minutes >= 15 && minutes <= 240)) throw new BackendError(422, "INVALID_ARGUMENTS", "A class must be between 15 minutes and 4 hours long.");
    return addClass(sid, { courseCode, kind, days, firstStart, firstEnd });
  }, 201);
}

/** `eventId`: one id, or several separated by commas (all the events of one class time). */
export async function DELETE(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const ids = str(new URL(request.url).searchParams.get("eventId"), "eventId", 8000).split(",");
    if (ids.length > 200 || ids.some((id) => !/^[A-Za-z0-9_.:-]{1,80}$/.test(id))) throw new BackendError(422, "INVALID_ARGUMENTS", "eventId is malformed");
    return removeClasses(sid, ids);
  });
}
