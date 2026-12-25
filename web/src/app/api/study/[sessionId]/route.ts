import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb } from "@/server/backend/workbook";

export async function DELETE(_: Request, { params }: { params: Promise<{ sessionId: string }> }) {
  return handle(async () => wb(await requireStudent(), "DELETE", `/study/${id((await params).sessionId, "sessionId")}`));
}
