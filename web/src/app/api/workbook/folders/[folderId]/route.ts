import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb } from "@/server/backend/workbook";

/** Removes a folder; its notes stay, outside any folder. */
export async function DELETE(_: Request, { params }: { params: Promise<{ folderId: string }> }) {
  return handle(async () => wb(await requireStudent(), "DELETE", `/folders/${id((await params).folderId, "folderId")}`));
}
