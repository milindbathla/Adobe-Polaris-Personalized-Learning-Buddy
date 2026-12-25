import { readStudentSheet } from "@/server/accounts/onboarding";
import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { addSheet } from "@/server/backend/past-semester";
import { requireStudent } from "@/server/backend/session";

const MAX_BYTES = 10 * 1024 * 1024;

/** Body: the grade sheet file. Query: filename. Reads it and adds its past courses to the student's record. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const name = (new URL(request.url).searchParams.get("filename") ?? "gradesheet.pdf").slice(0, 120);
    const bytes = await request.arrayBuffer();
    if (!bytes.byteLength) throw new BackendError(422, "INVALID_ARGUMENTS", "That file is empty.");
    if (bytes.byteLength > MAX_BYTES) throw new BackendError(413, "TOO_LARGE", "The file is larger than 10 MB.");
    return addSheet(sid, await readStudentSheet({ name, bytes }));
  });
}
