import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { optId, wb } from "@/server/backend/workbook";

const COLOURS = ["", "indigo", "seafoam", "orange", "violet", "pink", "teal", "graphite"];

/** WORK-002: a new folder, or a change to one (folderId): name, colour, course or skill. What is not sent stays. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    if (b.color !== undefined && !COLOURS.includes(b.color as string)) throw new BackendError(422, "INVALID_ARGUMENTS", "Unknown folder colour.");
    if (b.kind !== undefined && b.kind !== "course" && b.kind !== "skill") throw new BackendError(422, "INVALID_ARGUMENTS", "kind must be course or skill.");
    const course = typeof b.courseCode === "string" && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(b.courseCode) ? b.courseCode : undefined;
    return wb(sid, "POST", "/folders", { name: str(b.name, "name", 120), folder_id: optId(b.folderId, "folderId"), color: b.color, kind: b.kind, course_code: course });
  }, 201);
}
