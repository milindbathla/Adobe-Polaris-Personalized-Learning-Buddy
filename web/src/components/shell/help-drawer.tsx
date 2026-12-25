"use client";

import { ArrowRight, MessageSquare, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef } from "react";
import { askBuddy } from "@/lib/buddy";
import { ASSISTANT_NAME, ROUTES } from "@/lib/constants";

/** Help: there is no help service in the backend, so this is a short guide to each screen plus questions that
 *  open the Buddy chat (orchestrator /api/turn). Only questions the orchestrator answers from the student's own
 *  data are offered; "how many credits" and "how do I use this app" get "I don't have that information". */
const ASK = [
  "What's on this week?",
  "Why is my plan like this?",
  "What do you know about me?",
  "What should I study today?",
];

const SCREENS = [
  { href: ROUTES.dashboard, name: "Dashboard", what: "Ask Polaris, see today's schedule, your main goal and what to pick up next." },
  { href: ROUTES.roadmap, name: "Goals", what: "Your semester-by-semester courses and study steps towards your goal. Mark steps done or ask why they're there." },
  { href: ROUTES.timeline, name: "Timeline", what: "Your calendar: study blocks, tests and deadlines. Add your own events or move blocks." },
  { href: ROUTES.workbook, name: "Workbook", what: "Notes (upload a PDF to make one), flashcards, assignments, quizzes and exam prep." },
  { href: ROUTES.progress, name: "Progress", what: "Skill gaps for your goal, quiz results and study time. Generate a fresh plan from here." },
];

export function HelpDrawer({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; });

  // The same panel behaviour as notifications: no backdrop, closes on Escape or a click outside.
  useEffect(() => {
    ref.current?.focus();
    // the Help button closes the panel itself, so a press on it is not "outside"
    const away = (e: PointerEvent) => {
      const t = e.target as Element;
      if (!ref.current?.contains(t) && !t.closest("[data-help-toggle]")) close.current();
    };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { close.current(); document.querySelector<HTMLElement>("[data-help-toggle]")?.focus(); } };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, []);

  return (
    <div ref={ref} role="dialog" aria-label="Help" tabIndex={-1}
      className="fixed top-[60px] right-3 z-50 flex max-h-[calc(100dvh-76px)] w-[min(400px,calc(100vw-24px))] flex-col rounded-[20px] border border-line bg-page shadow-[0_18px_48px_rgb(0_0_0/0.16)] outline-none sm:right-5">
      <div className="flex items-start gap-2 p-4 pb-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-bold text-ink">Help</h2>
          <p className="text-[13px] text-muted">How the app works, and what you can ask {ASSISTANT_NAME}</p>
        </div>
        <button type="button" aria-label="Close help" onClick={onClose}
          className="grid size-[30px] shrink-0 place-items-center rounded-full border border-line bg-surface text-sub hover:bg-fill hover:text-ink">
          <X aria-hidden className="size-4" />
        </button>
      </div>
      <div className="min-h-0 overflow-y-auto overscroll-contain px-4 pb-4">
      <section aria-labelledby="help-ask" className="grid gap-2">
        <h3 id="help-ask" className="text-sm font-bold text-ink">Ask {ASSISTANT_NAME}</h3>
        <p className="text-[13px] text-muted">
          {ASSISTANT_NAME} answers from your plan, calendar and what you&rsquo;ve told it. It can also move study blocks or
          change your goal. It asks first before big changes, and small ones can be undone.
        </p>
        <ul className="grid gap-1">
          {ASK.map((q) => (
            <li key={q}>
              <button type="button" onClick={() => { onClose(); askBuddy({ text: q }); }}
                className="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm text-ink hover:bg-fill">
                <MessageSquare aria-hidden className="size-4 shrink-0 text-muted" />{q}
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="help-screens" className="mt-6 grid gap-2">
        <h3 id="help-screens" className="text-sm font-bold text-ink">Where things are</h3>
        <ul className="grid gap-1">
          {SCREENS.map((s) => (
            <li key={s.href}>
              <Link href={s.href} onClick={onClose} className="flex items-start gap-3 rounded-xl px-3 py-2.5 hover:bg-fill">
                <span className="grid min-w-0 flex-1 gap-0.5">
                  <b className="text-sm text-ink">{s.name}</b>
                  <span className="text-xs text-muted">{s.what}</span>
                </span>
                <ArrowRight aria-hidden className="mt-0.5 size-4 shrink-0 text-faint" />
              </Link>
            </li>
          ))}
        </ul>
      </section>
      </div>
    </div>
  );
}
