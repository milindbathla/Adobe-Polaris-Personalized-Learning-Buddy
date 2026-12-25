import { chatAgent } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

/** Erases the student's chat log (decision C3). The chat agent refuses anything but its typed phrase. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    return chatAgent("POST", `/api/students/${encodeURIComponent(sid)}/forget-chats`, { confirm: b.confirm });
  });
}
