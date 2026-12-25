import { BackendError } from "@/server/backend/client";
import { handle, isoWithZone, readBody, str } from "@/server/backend/http";
import { assignmentsData } from "@/server/backend/projections/assignments";
import { requireStudent } from "@/server/backend/session";
import { optId, wb } from "@/server/backend/workbook";

/** WB03: the student's assignments (Postgres, through the workbook service), by week and course. */
export function GET() {
  return handle(async () => assignmentsData(await requireStudent()));
}

/** WORK-013: add an assignment with its deliverables. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const deliverables = Array.isArray(b.deliverables) ? b.deliverables.filter((d): d is string => typeof d === "string" && !!d.trim()) : [];
    if (deliverables.length > 20) throw new BackendError(422, "INVALID_ARGUMENTS", "An assignment holds up to 20 deliverables.");
    if (deliverables.some((d) => d.trim().length > 120)) throw new BackendError(422, "INVALID_ARGUMENTS", "Keep each deliverable to 120 characters.");
    if (b.description !== undefined && typeof b.description !== "string") throw new BackendError(422, "INVALID_ARGUMENTS", "description must be text");
    return wb(sid, "POST", "/assignments", {
      kind: "assignment", title: str(b.title, "title", 200),
      course_code: typeof b.courseCode === "string" && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(b.courseCode) ? b.courseCode : undefined,
      due_at: b.dueAt === undefined ? undefined : isoWithZone(b.dueAt, "dueAt"), description: ((b.description as string | undefined) ?? "").slice(0, 4000),
      deliverables: deliverables.map((name) => ({ name: name.trim(), done: false })),
      idem_key: optId(b.requestKey, "requestKey"),
    });
  }, 201);
}
