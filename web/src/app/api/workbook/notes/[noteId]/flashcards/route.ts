import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb } from "@/server/backend/workbook";

/** WORK-011: flashcards made from a note by the Flashcard Engine (LLM through LiteLLM; the note is sent as data). */
export async function POST(_: Request, { params }: { params: Promise<{ noteId: string }> }) {
  return handle(async () => wb(await requireStudent(), "POST", `/notes/${id((await params).noteId, "noteId")}/flashcards`, {}, undefined, true), 201);
}
