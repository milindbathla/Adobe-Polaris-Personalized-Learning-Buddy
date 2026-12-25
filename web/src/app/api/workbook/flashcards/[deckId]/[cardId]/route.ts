import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, optId, wb } from "@/server/backend/workbook";

type P = { params: Promise<{ deckId: string; cardId: string }> };

/** A review: grade 0-5 (below 3 = forgot); the next due date is computed by the service (SM-2). */
export async function POST(request: Request, { params }: P) {
  return handle(async () => {
    const sid = await requireStudent();
    const { deckId, cardId } = await params;
    const b = await readBody(request);
    if (!Number.isInteger(b.grade) || (b.grade as number) < 0 || (b.grade as number) > 5) throw new BackendError(422, "INVALID_ARGUMENTS", "grade must be 0-5");
    return wb(sid, "POST", `/decks/${id(deckId, "deckId")}/cards/${id(cardId, "cardId")}/review`, { grade: b.grade, idem_key: optId(b.requestKey, "requestKey") });
  });
}

export async function DELETE(_: Request, { params }: P) {
  return handle(async () => {
    const { deckId, cardId } = await params;
    return wb(await requireStudent(), "DELETE", `/decks/${id(deckId, "deckId")}/cards/${id(cardId, "cardId")}`);
  });
}
