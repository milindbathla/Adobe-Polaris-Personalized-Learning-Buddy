import { catalogue } from "@/server/backend/catalogue";
import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { optId, wb, type Folder, type NoteRow } from "@/server/backend/workbook";

/** A note's course is optional, but a code that cannot be one is refused rather than dropped. */
async function courseCode(v: unknown) {
  if (v === undefined || v === null || v === "") return undefined;
  if (typeof v !== "string" || !/^[A-Z]{2,5}\d{3}[A-Z]?$/.test(v)) throw new BackendError(422, "INVALID_ARGUMENTS", "That doesn’t look like a course code (for example CHE311).");
  if (!(await catalogue()).courses.has(v)) throw new BackendError(422, "INVALID_ARGUMENTS", `There is no course ${v} in the catalogue.`);
  return v;
}

/** WB02: the student's folders and notes (Postgres, through the workbook service). */
export async function GET(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const q = new URL(request.url).searchParams;
    const [folders, notes] = await Promise.all([
      wb<{ folders: Folder[] }>(sid, "GET", "/folders"),
      wb<{ notes: NoteRow[] }>(sid, "GET", "/notes", undefined, { query: q.get("q")?.slice(0, 100), folder_id: optId(q.get("folder"), "folder") }),
    ]);
    return { folders: folders.folders, notes: notes.notes };
  });
}

/** WORK-004: a new note. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    if (b.body !== undefined && typeof b.body !== "string") throw new BackendError(422, "INVALID_ARGUMENTS", "body must be text");
    return wb(sid, "POST", "/notes", {
      title: str(b.title, "title", 200), body: (b.body as string | undefined) ?? "", folder_id: optId(b.folderId, "folderId"),
      course_code: await courseCode(b.courseCode),
      idem_key: optId(b.requestKey, "requestKey"),
    });
  }, 201);
}
