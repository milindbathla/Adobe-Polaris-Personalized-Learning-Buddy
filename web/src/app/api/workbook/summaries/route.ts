import { BackendError, gateway } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id } from "@/server/backend/workbook";

/** "Summarise notes": points to revise from up to 10 chosen notes. One model call (after scanning any PDF among them
 *  that was not read yet, hence the long timeout); no summary is stored. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const { noteIds } = await readBody(request);
    if (!Array.isArray(noteIds) || !noteIds.length || noteIds.length > 10) throw new BackendError(422, "INVALID_ARGUMENTS", "Choose between 1 and 10 notes.");
    return gateway("POST", `/workbook/students/${encodeURIComponent(sid)}/summaries`,
      { note_ids: noteIds.map((v) => id(v, "noteId")) }, { timeoutMs: 420_000 });
  });
}
