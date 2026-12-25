import { useEffect } from "react";
import { useApi } from "@/hooks/use-api";

/** Deck colours, from the app palette. A deck keeps its colour; the answer face takes the next one along. */
const NAMES = ["teal", "violet", "orange", "pink", "blue"] as const;
export type DeckTone = (typeof NAMES)[number];

export function deckTone(deckId: string, shift = 0): DeckTone {
  let h = 0;
  for (let k = 0; k < deckId.length; k++) h = (h * 31 + deckId.charCodeAt(k)) >>> 0;
  return NAMES[(h + shift) % NAMES.length];
}

export const toneSoft = (t: DeckTone) => `var(--color-${t}-soft)`;
export const toneInk = (t: DeckTone) => `var(--color-${t === "blue" ? "blue-ink" : `${t}-ink`})`;
export const toneSolid = (t: DeckTone) => (t === "blue" ? "var(--color-accent)" : `var(--color-${t})`);
/** A soft diagonal wash of the tone into the surface colour. */
export const toneGradient = (t: DeckTone) => `linear-gradient(145deg, ${toneSoft(t)}, color-mix(in srgb, ${toneSoft(t)} 45%, var(--color-surface)))`;

/** A card nobody has reviewed yet ("Not reviewed yet" in the list). */
export const isNewCard = (c: { reps: number | null; due_at?: string | null }) => !c.reps && !c.due_at;

export const CHANGED = "flashcards:changed";
/** Tell the Workbook header that cards were reviewed, added or removed, so its "new" dot is recounted. */
export const flashcardsChanged = () => window.dispatchEvent(new Event(CHANGED));

/** How many cards were never reviewed, read from the cards list the tab already uses (no separate count is served). */
export function useNewFlashcardCount(): number {
  const { data, retry } = useApi<{ cards: { reps: number | null }[] }>("/api/workbook/flashcards");
  useEffect(() => {
    window.addEventListener(CHANGED, retry);
    return () => window.removeEventListener(CHANGED, retry);
  }, [retry]);
  return data ? data.cards.filter(isNewCard).length : 0;
}
