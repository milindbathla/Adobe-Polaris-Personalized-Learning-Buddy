"use client";

import { Fragment, useEffect, useState } from "react";
import { cn } from "@/lib/cn";

/**
 * Motion only: a reply that has just arrived shows word by word (the text is already complete; this only reveals it),
 * (each word sharpens from a slight blur as it appears), and whatever belongs under it fades in last. Replies loaded from history, or any reply when the student asked for
 * less motion, show at once. The screen reader always gets the full text.
 */
const fresh = new Set<string>();

let drafted = false;
/** The reply was already shown while it was written (ThinkingLine): the next reply appears at once, not typed again. */
export function noteDraft(shown = true) {
  drafted = shown;
}

/** Call with a message id just before the reply is added, so that message (and only that one) plays the reveal. */
export function markFresh(id: string) {
  if (drafted) {
    drafted = false;
    return;
  }
  fresh.add(id);
  setTimeout(() => fresh.delete(id), 4000);
}

const reduced = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const isFresh = (id: string) => fresh.has(id) && !reduced();

const SPACE = /^\s*$/;
const wordCount = (text: string) => text.split(/\s+/).filter(Boolean).length;
/** About 35 ms a word, squeezed so a long answer still finishes within about 1.5 s. */
const perWord = (words: number) => Math.min(35, 1500 / Math.max(words, 1));

type Run = { text: string; bold?: boolean; code?: boolean };

const INLINE = /(`[^`\n]+`|(?<!\w)\*\*(?=\S)[^\n]*?\S\*\*)/;

/** The little markdown a reply uses (bold, inline code, list and heading markers) as runs of text. Everything is
 *  rendered as React text, never as HTML; anything unmatched stays as written. */
function inline(text: string, bold = false): Run[] {
  return text.split(INLINE).flatMap((part, i): Run[] => {
    if (!part) return [];
    if (i % 2 === 0) return [{ text: part, bold }];
    return part.startsWith("`") ? [{ text: part.slice(1, -1), bold, code: true }] : inline(part.slice(2, -2), true);
  });
}
const runsOf = (text: string) => inline(text.replace(/^([ \t]*)[-*][ \t]+/gm, "$1• ").replace(/^#{1,6}[ \t]+/gm, ""));

function mark(run: Run, key: number, children: React.ReactNode, hidden = false) {
  const inner = run.code ? <code className={cn("rounded bg-fill px-1 font-mono text-[0.92em]", hidden && "invisible")}>{children}</code> : children;
  return run.bold ? <strong key={key}>{inner}</strong> : <Fragment key={key}>{inner}</Fragment>;
}
const marked = (runs: Run[]) => runs.map((r, i) => mark(r, i, r.text));

/** The answer text; for a fresh reply it types out, otherwise it is a plain paragraph. */
export function TypedText({ id, text, className }: { id: string; text: string; className?: string }) {
  const [animate] = useState(() => isFresh(id));
  const runs = runsOf(text);
  const parts = runs.map((r) => r.text.split(/(\s+)/));
  const total = parts.flat().filter((p) => !SPACE.test(p)).length;
  const [words, setWords] = useState(animate ? 0 : total);

  useEffect(() => {
    if (!animate) return;
    const per = perWord(total);
    const t0 = performance.now();
    let raf = 0;
    const step = (now: number) => {
      const n = Math.min(total, Math.floor((now - t0) / per) + 1);
      setWords(n);
      if (n < total) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [animate, total]);

  // once every word is shown the reply is one plain paragraph again: the hidden screen-reader copy below stayed in the
  // page after the reveal, and selecting the reply copied its text twice
  if (!animate || words >= total) return <p className={className}>{marked(runs)}</p>;

  // The unrevealed rest stays in place but invisible, so the paragraph does not grow or re-wrap while it types.
  // `at[i][j]`: the number of words up to and including that part.
  const before = parts.map((_, i) => parts.slice(0, i).flat().filter((p) => !SPACE.test(p)).length);
  const at = parts.map((run, i) => run.map((_, j) => before[i] + run.slice(0, j + 1).filter((p) => !SPACE.test(p)).length));
  return (
    <p className={className}>
      <span className="sr-only">{marked(runs)}</span>
      <span aria-hidden>
        {runs.map((r, i) => mark(r, i, parts[i].map((part, j) => (SPACE.test(part)
          ? part
          : <span key={j} className={at[i][j] <= words ? "soft-word" : "invisible"}>{part}</span>)), before[i] >= words))}
      </span>
    </p>
  );
}

/** Wraps the parts under a fresh reply (sources, cards, chips) so they fade in once the typing is done. */
export function RevealTail({ id, text, className, children }: { id: string; text: string; className?: string; children: React.ReactNode }) {
  const [delay] = useState(() => (isFresh(id) ? Math.round(wordCount(text) * perWord(wordCount(text))) : null));
  return (
    <div className={cn(className, "empty:hidden", delay !== null && "fade-in")} style={delay === null ? undefined : { animationDelay: `${delay}ms` }}>
      {children}
    </div>
  );
}
