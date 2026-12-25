import { readGradesheet } from "@/server/accounts/onboarding";
import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";

const MAX_BYTES = 10 * 1024 * 1024;

/** Body: the gradesheet file. Query: filename. Gives the values to fill the academic details form with. */
export async function POST(request: Request) {
  return handle(async () => {
    const name = (new URL(request.url).searchParams.get("filename") ?? "gradesheet.pdf").slice(0, 120);
    const bytes = await request.arrayBuffer();
    if (!bytes.byteLength) throw new BackendError(422, "INVALID_ARGUMENTS", "That file is empty.");
    if (bytes.byteLength > MAX_BYTES) throw new BackendError(413, "TOO_LARGE", "The file is larger than 10 MB.");
    return readGradesheet({ name, bytes });
  });
}
