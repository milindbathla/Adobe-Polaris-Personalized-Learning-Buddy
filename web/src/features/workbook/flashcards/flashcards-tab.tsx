"use client";

import { ArrowLeft, ArrowRight, Plus, RotateCcw, Trash2 } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState, useLayoutEffect } from "react";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { MathText } from "@/components/ui/math-text";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError, requestKey } from "@/lib/api";
import { cn } from "@/lib/cn";
import { PdfDropZone, PdfUpload } from "../shared/pdf-upload";
import { shortDate } from "../shared/format";
import { CardMenu, CountPill, Panel } from "../shared/ui";
import type { TabViewProps } from "../workbook";
import { deckTone, flashcardsChanged, isNewCard, toneGradient, toneInk, toneSolid } from "./deck-style";

interface Deck { deck_id: string; title: string; model: string; cards: number; due: number; note_id: string | null }
interface Card { deck_id: string; card_id: string; question: string; answer: string; due_at: string | null; interval_days: number | null; reps: number | null }

/** How well the student remembered, on the SM-2 scale the service schedules with. Keys 1-4 pick them in order. */
const GRADES = [
  { grade: 1, label: "Forgot", hint: "again tomorrow", pill: "bg-red-soft text-red" },
  { grade: 3, label: "Hard", hint: "soon", pill: "bg-orange-soft text-orange-ink" },
  { grade: 4, label: "Good", hint: "later", pill: "bg-teal-soft text-teal-ink" },
  { grade: 5, label: "Easy", hint: "much later", pill: "bg-blue-soft text-blue-ink" },
];

/** The turn: about the Y axis, half a second. Component-local, so globals.css stays as it is. Reduce-motion just swaps the faces. */
const FLIP_CSS = `
.fc-scene { perspective: 1400px; }
.fc-card { position: relative; width: 100%; height: 100%; transform-style: preserve-3d; transition: transform 0.5s ease; }
.fc-card[data-flipped="true"] { transform: rotateY(180deg); }
.fc-face { position: absolute; inset: 0; backface-visibility: hidden; -webkit-backface-visibility: hidden; }
.fc-back { transform: rotateY(180deg); }
@media (prefers-reduced-motion: reduce) { .fc-card { transition: none; } }
`;

/** "Lecture26_ME301_Notes-3f2a…-uuid" becomes "Lecture26 ME301 Notes": drop the file type, a trailing id or date, and underscores. */
export function cleanDeckTitle(raw: string): string {
  const t = raw
    .replace(/\.pdf$/i, "")
    .replace(/[\s_-]*[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$/i, "")
    .replace(/[\s_-]+\d{6,14}$/, "")
    .replace(/[_]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return t || raw.trim() || "Untitled deck";
}

/** WORK-030: decks, a review session over the cards due (spaced repetition), and cards added by hand. */
export function FlashcardsTab({ creating, onCreated, onNew }: TabViewProps) {
  // null = the decks list. "all" = every deck (used by "Review all due").
  // the open deck is in the URL, so browser Back returns to the list instead of leaving the workbook
  const deck = useSearchParams().get("deck");
  const setDeck = (id: string | null) => window.history.pushState(null, "", `?tab=flashcards${id ? `&deck=${encodeURIComponent(id)}` : ""}`);
  const [mode, setMode] = useState<"review" | "browse">("review");
  const [editing, setEditing] = useState(false);
  const path = `/api/workbook/flashcards?${new URLSearchParams({ ...(deck && deck !== "all" ? { deck } : {}), ...(deck && mode === "review" ? { due: "1" } : {}) })}`;
  const { data, error, retry } = useApi<{ decks: Deck[]; cards: Card[] }>(path);
  const adding = editing || creating;
  const setAdding = (on: boolean) => {
    setEditing(on);
    if (!on && creating) onCreated(false);
  };
  const openDeck = (id: string, m: "review" | "browse" = "review") => { setDeck(id); setMode(m); setAdding(false); };
  const toList = () => { setDeck(null); setAdding(false); };

  if (error) return <ErrorState message={error} onRetry={retry} />;
  if (!data) return <LoadingState label="Loading your flashcards" variant="cards" />;
  const current = deck && deck !== "all" ? data.decks.find((d) => d.deck_id === deck) : undefined;
  const totalDue = data.decks.reduce((n, d) => n + d.due, 0);
  const onPdf = (r: { deck?: { deck_id: string } | null }) => { if (r.deck) openDeck(r.deck.deck_id, "browse"); retry(); };

  // The card editor is its own view, with its own way back.
  if (adding) {
    return (
      <div className="fade-in grid gap-4">
        <Button variant="ghost" size="sm" className="w-fit" onClick={() => setAdding(false)}>
          <ArrowLeft aria-hidden className="size-4" />{deck ? "Back to deck" : "Back to decks"}
        </Button>
        <NewCard deckId={current?.deck_id ?? null} onAdded={() => { setAdding(false); retry(); flashcardsChanged(); }} onCancel={() => setAdding(false)} />
      </div>
    );
  }

  if (!deck) {
    const decks = data.decks.filter((d) => d.cards > 0); // a deck whose cards were all removed is not listed
    return (
      <div className="fade-in grid gap-4">
        <Panel title="Decks" aside={`${decks.length} ${decks.length === 1 ? "deck" : "decks"}`}
          action={
            <span className="flex flex-wrap items-center gap-2">
              <CountPill>{decks.length}</CountPill>
              <PdfUpload flashcards label="Cards from a PDF" className="border border-line bg-surface" onDone={onPdf} />
              {totalDue > 0 && <Button size="sm" variant="secondary" onClick={() => openDeck("all")}>Review all due ({totalDue})</Button>}
              <Button size="sm" variant="accent" onClick={onNew}><Plus aria-hidden className="size-4" />New card</Button>
            </span>
          }>
          {!decks.length ? (
            <div className="grid gap-4">
              <EmptyState title="No decks yet" hint="Make cards from a note or a PDF, or add one by hand with “New card”." />
              <PdfDropZone flashcards title="Drop a PDF to make flashcards from it" hint="Lecture notes, slides or a scanned page · PDF up to 15 MB" onDone={onPdf} />
            </div>
          ) : (
            <ul className="grid gap-3.5 sm:grid-cols-2 xl:grid-cols-3">
              {decks.map((d) => <DeckCard key={d.deck_id} deck={d} fresh={data.cards.filter((c) => c.deck_id === d.deck_id && isNewCard(c)).length} onOpen={openDeck} />)}
            </ul>
          )}
        </Panel>
      </div>
    );
  }

  const title = deck === "all" ? "All decks" : cleanDeckTitle(current?.title ?? "");
  return (
    <div className="fade-in grid gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="ghost" size="sm" onClick={toList}><ArrowLeft aria-hidden className="size-4" />Back to decks</Button>
        <h2 className="min-w-0 flex-1 truncate text-lg font-bold text-ink" title={deck === "all" ? title : current?.title}>{title}</h2>
        {current && <Chip tone={current.due ? "notice" : "soft"}>{current.due} due</Chip>}
        <Button size="sm" variant="secondary" onClick={onNew}><Plus aria-hidden className="size-4" />New card</Button>
      </div>
      <div role="tablist" aria-label="Mode" className="flex w-fit rounded-full bg-hover p-1">
        {(["review", "browse"] as const).map((m) => (
          <button key={m} type="button" role="tab" aria-selected={mode === m} onClick={() => setMode(m)}
            className={cn("h-8 rounded-full px-4 text-sm", mode === m ? "bg-surface font-bold text-ink shadow-sm" : "text-sub")}>
            {m === "review" ? "Review due" : "All cards"}
          </button>
        ))}
      </div>
      {mode === "review"
        ? <Review key={path} cards={data.cards} onDone={retry} onBack={toList} onBrowse={() => setMode("browse")} />
        : <Browse cards={data.cards} onChanged={retry} onAdd={() => setAdding(true)} />}
    </div>
  );
}

function DeckCard({ deck, fresh, onOpen }: { deck: Deck; fresh: number; onOpen: (id: string, mode?: "review" | "browse") => void }) {
  const title = cleanDeckTitle(deck.title);
  const tone = deckTone(deck.deck_id);
  const rested = Math.round(((deck.cards - deck.due) / deck.cards) * 100);
  return (
    <li className="grid min-w-0 content-start gap-2.5 rounded-2xl border border-line bg-surface p-4 transition-shadow hover:shadow-[0_6px_18px_rgba(0,0,0,0.07)]">
      <span className="flex items-center gap-2">
        <span aria-hidden className="size-2.5 shrink-0 rounded-[3px]" style={{ background: toneSolid(tone) }} />
        <b className="text-[13px] text-ink">{deck.model !== "manual" ? "From a note" : "My cards"}</b>
        {deck.due > 0 && <Chip tone="negative">Due</Chip>}
        {fresh > 0 && <span role="img" aria-label="New flashcards" title={`${fresh} new, not reviewed yet`} className="size-2 shrink-0 rounded-full bg-accent" />}
        <CardMenu label={`Deck options for ${title}`} className="relative ml-auto" items={[{ label: "Rename" }, { label: "Assign color" }, { label: "Delete" }]} />
      </span>
      <b className="truncate text-base text-ink" title={deck.title}>{title}</b>
      <span className="text-[13px] text-muted">{deck.cards} {deck.cards === 1 ? "card" : "cards"} · {deck.due ? `${deck.due} due today` : "nothing due"}</span>
      <span role="img" aria-label={`${rested}% not due`} className="h-1.5 overflow-hidden rounded-full bg-fill">
        <span className="block h-full rounded-full" style={{ width: `${rested}%`, background: toneSolid(tone) }} />
      </span>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="secondary" disabled={!deck.due} onClick={() => onOpen(deck.deck_id, "review")}>Review</Button>
        <Button size="sm" variant="secondary" onClick={() => onOpen(deck.deck_id, "browse")}>All cards</Button>
      </div>
    </li>
  );
}

function Review({ cards, onDone, onBack, onBrowse }: { cards: Card[]; onDone: () => void; onBack: () => void; onBrowse: () => void }) {
  const [i, setI] = useState(0);
  const [shown, setShown] = useState(false);
  const [pending, setPending] = useState(false);
  // grade given to each card in this session, by index
  const [rated, setRated] = useState<Record<number, number>>({});
  const card = cards[i];
  const tone = card ? deckTone(card.deck_id) : "teal";
  const backTone = card ? deckTone(card.deck_id, 2) : "violet";
  const ref = useRef({ i, shown, pending, n: cards.length });
  useLayoutEffect(() => { ref.current = { i, shown, pending, n: cards.length }; });

  const go = useCallback((to: number) => { setI(Math.max(0, Math.min(ref.current.n, to))); setShown(false); }, []);
  const grade = useCallback(async (g: number) => {
    const c = cards[ref.current.i];
    if (!c || ref.current.pending) return;
    setPending(true);
    try {
      await api(`/api/workbook/flashcards/${encodeURIComponent(c.deck_id)}/${encodeURIComponent(c.card_id)}`,
        { method: "POST", body: JSON.stringify({ grade: g, requestKey: requestKey("rev") }) });
      setRated((r) => ({ ...r, [ref.current.i]: g }));
      flashcardsChanged();
      go(ref.current.i + 1);
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "That review wasn’t saved.");
    }
    setPending(false);
  }, [cards, go]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement | null;
      if (t && (t.isContentEditable || /^(input|textarea|select)$/i.test(t.tagName))) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const s = ref.current;
      if (s.i >= s.n) return;
      if (e.key === " " && !(t && /^(button|a)$/i.test(t.tagName))) { e.preventDefault(); setShown((v) => !v); }
      else if (e.key === "ArrowRight") go(s.i + 1);
      else if (e.key === "ArrowLeft") go(s.i - 1);
      else if (s.shown && ["1", "2", "3", "4"].includes(e.key)) void grade(GRADES[Number(e.key) - 1].grade);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, grade]);

  if (!cards.length) {
    return (
      <div className="grid justify-items-center gap-3">
        <EmptyState title="Nothing due right now" hint="Cards come back when they are due. Browse all cards to read them anyway." />
        <div className="flex gap-2">
          <Button variant="primary" onClick={onBrowse}>Browse all cards</Button>
          <Button variant="secondary" onClick={onBack}>Back to decks</Button>
        </div>
      </div>
    );
  }

  if (!card) {
    const counts = GRADES.map((g) => ({ ...g, n: Object.values(rated).filter((r) => r === g.grade).length }));
    return (
      <div className="grid justify-items-center gap-4 rounded-2xl border border-line bg-surface p-10 text-center">
        <p className="text-lg font-bold text-ink">Session done: {Object.keys(rated).length} of {cards.length} {cards.length === 1 ? "card" : "cards"} reviewed.</p>
        <div className="flex flex-wrap justify-center gap-2">
          {counts.filter((c) => c.n).map((c) => <Chip key={c.grade} tone={c.grade === 1 ? "negative" : c.grade === 3 ? "notice" : "positive"}>{c.label}: {c.n}</Chip>)}
        </div>
        <div className="flex flex-wrap justify-center gap-2">
          <Button variant="accent" onClick={() => { setRated({}); go(0); }}><RotateCcw aria-hidden className="size-4" />Review again</Button>
          <Button variant="secondary" onClick={onBack}>Back to decks</Button>
          <Button variant="ghost" onClick={onDone}>Check for more due cards</Button>
        </div>
      </div>
    );
  }

  return (
    <div className="grid gap-3 rounded-2xl border border-line bg-surface p-4 sm:p-6">
      <div className="flex items-center gap-3">
        <p className="text-xs font-bold tracking-widest text-muted uppercase">Card {i + 1} of {cards.length}</p>
        <div aria-hidden className="h-1.5 flex-1 overflow-hidden rounded-full bg-fill">
          <div className="h-full rounded-full bg-ink transition-[width]" style={{ width: `${(i / cards.length) * 100}%` }} />
        </div>
      </div>
      <style>{FLIP_CSS}</style>
      {/* A real card with a question face and an answer face. It turns over on click, tap or Space (the card is one button,
          so Enter works too). Keyed per card, so the next card starts face up instead of turning back and showing its answer. */}
      <button key={card.card_id} type="button" aria-pressed={shown} aria-label={shown ? "Turn the card back to the question" : "Turn the card to see the answer"}
        onClick={() => setShown((v) => !v)}
        className="fc-scene mx-auto block aspect-[3/2] w-full max-w-[720px] cursor-pointer rounded-3xl text-left shadow-[0_10px_30px_-8px_rgba(0,0,0,0.18)] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-accent">
        <span data-flipped={shown} className="fc-card block">
          <span aria-hidden={shown} className="fc-face flex flex-col text-center rounded-3xl border border-line p-6 sm:p-8" style={{ background: toneGradient(tone) }}>
            <span className="text-xs font-bold tracking-widest uppercase" style={{ color: toneInk(tone) }}>Question</span>
            <span className="flex min-h-0 flex-1 overflow-y-auto py-2">
              <span className="my-auto block w-full text-xl leading-snug font-bold wrap-anywhere text-ink sm:text-2xl"><MathText text={card.question} /></span>
            </span>
            <span className="text-[12px] text-muted">Tap or press Space to turn over</span>
          </span>
          <span aria-hidden={!shown} className="fc-face fc-back flex flex-col text-center rounded-3xl border border-line p-6 sm:p-8" style={{ background: toneGradient(backTone) }}>
            <span className="text-xs font-bold tracking-widest uppercase" style={{ color: toneInk(backTone) }}>Answer</span>
            <span className="flex min-h-0 flex-1 overflow-y-auto py-2">
              <span className="my-auto block w-full text-lg leading-snug font-semibold wrap-anywhere whitespace-pre-line text-ink sm:text-xl"><MathText text={card.answer} /></span>
            </span>
          </span>
        </span>
      </button>
      {/* The slot keeps its height, so the card does not jump when the rating pills replace the hint. */}
      <div className="mx-auto grid min-h-[60px] w-full max-w-[720px] items-center">
        {shown ? (
          <div role="group" aria-label="How well did you remember it?" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {GRADES.map((g, k) => (
              <button key={g.grade} type="button" disabled={pending} onClick={() => void grade(g.grade)}
                className={cn("grid justify-items-center rounded-full px-3 py-2 text-center transition-opacity hover:opacity-80 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:opacity-50", g.pill)}>
                <b className="text-sm">{g.label} <kbd className="ml-1 rounded bg-surface/70 px-1 font-sans text-[11px] font-bold">{k + 1}</kbd></b>
                <span className="text-[12px] opacity-80">{g.hint}</span>
              </button>
            ))}
          </div>
        ) : (
          <Button variant="accent" className="mx-auto w-fit" onClick={() => setShown(true)}>Show answer</Button>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
        <Button size="sm" variant="secondary" disabled={i === 0} onClick={(e) => { if (e.detail) e.currentTarget.blur(); go(i - 1); }}><ArrowLeft aria-hidden className="size-4" />Previous card</Button>
        <Button size="sm" variant="secondary" onClick={(e) => { if (e.detail) e.currentTarget.blur(); go(i + 1); }}>{i + 1 === cards.length ? "Finish" : "Next card"}<ArrowRight aria-hidden className="size-4" /></Button>
        <p className="ml-auto hidden text-[12px] text-muted sm:block">Space flips · 1–4 rate · ← → move</p>
      </div>
    </div>
  );
}

function Browse({ cards, onChanged, onAdd }: { cards: Card[]; onChanged: () => void; onAdd: () => void }) {
  if (!cards.length) {
    return (
      <div className="grid justify-items-center gap-3">
        <EmptyState title="No cards here yet" hint="Add one by hand, or make cards from a PDF." />
        <Button variant="primary" onClick={onAdd}>New card</Button>
      </div>
    );
  }
  async function remove(c: Card) {
    if (!window.confirm("Remove this card?")) return;
    try {
      await api(`/api/workbook/flashcards/${encodeURIComponent(c.deck_id)}/${encodeURIComponent(c.card_id)}`, { method: "DELETE" });
      onChanged();
      flashcardsChanged();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The card couldn’t be removed.");
    }
  }
  return (
    <ul className="grid gap-2 md:grid-cols-2">
      {cards.map((c) => (
        <li key={`${c.deck_id}/${c.card_id}`} className="grid min-w-0 content-start gap-1.5 rounded-2xl border border-line border-l-[5px] bg-surface p-3.5"
          style={{ borderLeftColor: toneSolid(deckTone(c.deck_id)) }}>
          <b className="min-w-0 text-sm wrap-anywhere text-ink"><MathText text={c.question} /></b>
          <p className="min-w-0 text-sm wrap-anywhere whitespace-pre-line text-sub"><MathText text={c.answer} /></p>
          <span className="flex items-center gap-2 text-[12px] text-muted">
            {isNewCard(c) && <span role="img" aria-label="New flashcards" className="size-2 rounded-full bg-accent" />}
            {c.reps ? `Reviewed ${c.reps}× · next ${c.due_at ? shortDate(c.due_at) : "now"}` : c.due_at ? `Forgotten · next ${shortDate(c.due_at)}` : "Not reviewed yet"}
            <Button size="sm" variant="negative" className="ml-auto" aria-label="Remove card" onClick={() => void remove(c)}>
              <Trash2 aria-hidden className="size-3.5" />Remove
            </Button>
          </span>
        </li>
      ))}
    </ul>
  );
}

function NewCard({ deckId, onAdded, onCancel }: { deckId: string | null; onAdded: () => void; onCancel: () => void }) {
  const [q, setQ] = useState("");
  const [a, setA] = useState("");
  const [busy, setBusy] = useState(false);
  const [key] = useState(() => requestKey("card"));
  async function add() {
    setBusy(true);
    try {
      await api("/api/workbook/flashcards", { method: "POST", body: JSON.stringify({ question: q, answer: a, deckId: deckId ?? undefined, requestKey: key }) });
      toast.success("Card added.");
      onAdded();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The card couldn’t be added.");
    }
    setBusy(false);
  }
  return (
    <div className="grid gap-3 rounded-2xl border border-line bg-surface p-4">
      <h2 className="text-lg font-bold text-ink">New card</h2>
      <p className="text-xs text-muted">{deckId ? "Added to this deck." : "Added to “My cards”."} You can write maths like $x^2$ or $\Delta H$.</p>
      <textarea aria-label="Question" value={q} onChange={(e) => setQ(e.target.value)} rows={2} maxLength={2000} placeholder="Question" className="rounded-lg border border-line p-2 text-sm" />
      <textarea aria-label="Answer" value={a} onChange={(e) => setA(e.target.value)} rows={3} maxLength={4000} placeholder="Answer" className="rounded-lg border border-line p-2 text-sm" />
      {(q.includes("$") || a.includes("$")) && (
        <div className="grid gap-1 rounded-lg bg-fill p-3 text-sm text-ink">
          <p className="text-xs font-bold text-muted uppercase">Preview</p>
          <p className="break-words"><MathText text={q} /></p>
          <p className="break-words whitespace-pre-line text-sub"><MathText text={a} /></p>
        </div>
      )}
      <div className="flex gap-2">
        <Button variant="accent" pending={busy} disabled={!q.trim() || !a.trim()} onClick={() => void add()}>Add card</Button>
        <Button variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}
