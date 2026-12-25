import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { checkinCapstone } from "@/server/backend/practice";
import { requireStudent } from "@/server/backend/session";

export function POST(request: Request, { params }: { params: Promise<{ assignmentId: string }> }) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const p = b.progress === undefined || b.progress === null || b.progress === "" ? undefined : Number(b.progress);
    if (p !== undefined && (!Number.isInteger(p) || p < 0 || p > 100)) throw new BackendError(422, "INVALID_ARGUMENTS", "progress must be 0-100");
    return checkinCapstone(sid, (await params).assignmentId, str(b.note, "note", 2000), p);
  });
}
