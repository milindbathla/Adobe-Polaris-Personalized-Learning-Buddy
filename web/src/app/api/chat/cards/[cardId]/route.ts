import { toChat, sessionIdOk, type Reply } from "@/server/backend/chat";
import { BackendError, chatAgent } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

/** C02: the student's choice on a confirmation card. The chat agent owns the card state (open, done, expired). */
export async function POST(request: Request, { params }: { params: Promise<{ cardId: string }> }) {
  return handle(async () => {
    const sid = await requireStudent();
    const { cardId } = await params;
    const b = await readBody(request);
    if (!sessionIdOk(b.sessionId)) throw new BackendError(422, "INVALID_ARGUMENTS", "sessionId is invalid");
    const reply = await chatAgent<Reply>("POST", `/api/cards/${encodeURIComponent(cardId)}/respond`,
      { student_id: sid, session_id: b.sessionId, option_id: str(b.optionId, "optionId", 120) }, { timeoutMs: 150_000 });  // applying a full replan card rebuilds and validates every term
    return toChat(reply);
  });
}
