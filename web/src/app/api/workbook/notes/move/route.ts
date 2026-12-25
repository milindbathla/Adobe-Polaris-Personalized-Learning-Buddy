import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb } from "@/server/backend/workbook";

/** Puts notes into a folder (naming "Unfiled" makes a folder and moves its notes there). */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const { noteIds, folderId } = await readBody(request);
    if (!Array.isArray(noteIds) || !noteIds.length || noteIds.length > 500) throw new BackendError(422, "INVALID_ARGUMENTS", "Choose the notes to move.");
    return wb(sid, "POST", "/note-moves", { note_ids: noteIds.map((v) => id(v, "noteId")), folder_id: id(folderId, "folderId") });
  });
}
