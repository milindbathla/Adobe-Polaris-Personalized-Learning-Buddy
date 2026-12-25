import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb } from "@/server/backend/workbook";

/** The student's folders in the order given (drag, Move up, Move down). */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const { folderIds } = await readBody(request);
    if (!Array.isArray(folderIds) || !folderIds.length || folderIds.length > 200) throw new BackendError(422, "INVALID_ARGUMENTS", "folderIds is required");
    return wb(sid, "POST", "/folders/order", { folder_ids: folderIds.map((v) => id(v, "folderId")) });
  });
}
