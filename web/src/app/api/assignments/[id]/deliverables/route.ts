import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb, type AssignmentRow } from "@/server/backend/workbook";

/** WB04: the assignment's deliverables with their done state (the whole list; one write at a time from the screen). */
export async function PUT(request: Request, { params }: { params: Promise<{ id: string }> }) {
  return handle(async () => {
    const sid = await requireStudent();
    const aid = id((await params).id, "id");
    const list = await request.json().catch(() => null);
    if (!Array.isArray(list) || list.length > 20) throw new BackendError(422, "INVALID_ARGUMENTS", "Expected a list of up to 20 deliverables.");
    const deliverables = list.map((d) => {
      if (!d || typeof d.text !== "string" || !d.text.trim()) throw new BackendError(422, "INVALID_ARGUMENTS", "Each deliverable needs text.");
      if (d.text.trim().length > 120) throw new BackendError(422, "INVALID_ARGUMENTS", "Keep each deliverable to 120 characters.");
      return { name: d.text.trim(), done: Boolean(d.done) };
    });
    const cur = (await wb<{ assignments: AssignmentRow[] }>(sid, "GET", "/assignments", undefined, { kind: "assignment", limit: 500 }))
      .assignments.find((a) => a.assignment_id === aid);
    if (!cur) throw new BackendError(404, "NOT_FOUND", "No such assignment.");
    const r = await wb(sid, "PUT", `/assignments/${aid}`, {
      kind: "assignment", title: cur.title, course_code: cur.course_code ?? undefined, due_at: cur.due_at ?? undefined,
      description: cur.description, deliverables, expected_version: cur.version,
    });
    if (cur.status === "todo" && deliverables.some((d) => d.done)) await wb(sid, "POST", `/assignments/${aid}/status`, { status: "in_progress" });
    return r;
  });
}
