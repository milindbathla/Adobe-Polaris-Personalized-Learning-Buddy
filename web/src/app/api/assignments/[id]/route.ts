import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb, type AssignmentRow } from "@/server/backend/workbook";

type P = { params: Promise<{ id: string }> };
const STATUS = ["todo", "in_progress", "submitted", "cancelled"];

/** WORK-016: move an assignment on (in progress, submitted) or cancel it. Grades come from the course, not here.
 *  With `title` instead of `status`, renames it; every other field is saved back as it was. */
export async function PATCH(request: Request, { params }: P) {
  return handle(async () => {
    const sid = await requireStudent();
    const aid = id((await params).id, "id");
    const b = await readBody(request);
    if (b.title !== undefined) {
      const title = str(b.title, "title", 200);
      const cur = (await wb<{ assignments: AssignmentRow[] }>(sid, "GET", "/assignments", undefined, { kind: "assignment", limit: 500 }))
        .assignments.find((a) => a.assignment_id === aid);
      if (!cur) throw new BackendError(404, "NOT_FOUND", "No such assignment.");
      return wb(sid, "PUT", `/assignments/${aid}`, {
        kind: "assignment", title, course_code: cur.course_code ?? undefined, skill_id: cur.skill_id ?? undefined, due_at: cur.due_at ?? undefined,
        description: cur.description, deliverables: cur.deliverables, expected_version: cur.version,
      });
    }
    if (typeof b.status !== "string" || !STATUS.includes(b.status)) throw new BackendError(422, "INVALID_ARGUMENTS", `status must be one of ${STATUS.join(", ")}`);
    return wb(sid, "POST", `/assignments/${aid}/status`, { status: b.status });
  });
}

export async function DELETE(_: Request, { params }: P) {
  return handle(async () => wb(await requireStudent(), "DELETE", `/assignments/${id((await params).id, "id")}`));
}
