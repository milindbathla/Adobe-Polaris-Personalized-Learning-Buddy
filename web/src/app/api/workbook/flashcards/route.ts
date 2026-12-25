import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { optId, wb, type Card, type Deck } from "@/server/backend/workbook";

/** WORK-030: decks with their due counts, and the cards of one deck (or every card due now). */
export async function GET(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const q = new URL(request.url).searchParams;
    const deck = optId(q.get("deck"), "deck");
    const [decks, cards] = await Promise.all([
      wb<{ decks: Deck[] }>(sid, "GET", "/decks"),
      wb<{ cards: Card[] }>(sid, "GET", "/cards", undefined, { deck_id: deck, due_only: q.get("due") === "1" ? true : undefined, limit: 200 }),
    ]);
    return { decks: decks.decks, cards: cards.cards };
  });
}

/** A card made by hand: into a deck, a note's deck, or "My cards". */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    return wb(sid, "POST", "/cards", { question: str(b.question, "question", 2000), answer: str(b.answer, "answer", 4000),
      deck_id: optId(b.deckId, "deckId"), note_id: optId(b.noteId, "noteId"), idem_key: optId(b.requestKey, "requestKey") });
  }, 201);
}
