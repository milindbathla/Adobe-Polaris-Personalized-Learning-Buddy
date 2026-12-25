import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { optId, wb } from "@/server/backend/workbook";

const MAX_BYTES = 15 * 1024 * 1024;

/** A photo, video, PDF or Word file as a note of its own, saved at once (no model reads it here). Body: the file; query: filename, title,
 *  folder, course. The backend checks the file's first bytes against its name. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const q = new URL(request.url).searchParams;
    const filename = (q.get("filename") ?? "").replace(/[^\w .()-]/g, "_").slice(-120);
    const bytes = Buffer.from(await request.arrayBuffer());
    if (!bytes.length) throw new BackendError(422, "INVALID_ARGUMENTS", "The file is empty.");
    if (bytes.length > MAX_BYTES) throw new BackendError(413, "TOO_LARGE", "The file is larger than 15 MB.");
    const course = q.get("course");
    return wb(sid, "POST", "/files", {
      filename, content_b64: bytes.toString("base64"), title: q.get("title")?.slice(0, 200) || undefined,
      folder_id: optId(q.get("folder"), "folder"),
      course_code: course && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(course) ? course : undefined,
    }, undefined, 120_000);
  }, 201);
}
