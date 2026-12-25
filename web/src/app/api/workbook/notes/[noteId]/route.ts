import { catalogue } from "@/server/backend/catalogue";
import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, optId, wb } from "@/server/backend/workbook";

/** As in ../route.ts: a code that cannot be a course is refused rather than dropped. */
async function courseCode(v: unknown) {
  if (v === undefined || v === null || v === "") return undefined;
  if (typeof v !== "string" || !/^[A-Z]{2,5}\d{3}[A-Z]?$/.test(v)) throw new BackendError(422, "INVALID_ARGUMENTS", "That doesn’t look like a course code (for example CHE311).");
  if (!(await catalogue()).courses.has(v)) throw new BackendError(422, "INVALID_ARGUMENTS", `There is no course ${v} in the catalogue.`);
  return v;
}

type P = { params: Promise<{ noteId: string }> };

export async function GET(_: Request, { params }: P) {
  return handle(async () => wb(await requireStudent(), "GET", `/notes/${id((await params).noteId, "noteId")}`));
}

/** An edit; expectedVersion guards against overwriting a newer save from another tab. */
export async function PUT(request: Request, { params }: P) {
  return handle(async () => {
    const sid = await requireStudent();
    const noteId = id((await params).noteId, "noteId");
    const b = await readBody(request);
    if (typeof b.body !== "string") throw new BackendError(422, "INVALID_ARGUMENTS", "body must be text");
    await wb(sid, "GET", `/notes/${noteId}`);  // an edit never creates a note: 404 when it does not exist
    return wb(sid, "PUT", `/notes/${noteId}`, {
      title: str(b.title, "title", 200), body: b.body, folder_id: optId(b.folderId, "folderId"),
      course_code: await courseCode(b.courseCode),
      expected_version: typeof b.expectedVersion === "number" ? b.expectedVersion : undefined,
    });
  });
}

export async function DELETE(_: Request, { params }: P) {
  return handle(async () => wb(await requireStudent(), "DELETE", `/notes/${id((await params).noteId, "noteId")}`));
}
