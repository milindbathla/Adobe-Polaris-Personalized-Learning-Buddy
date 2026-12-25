"use client";

import { X } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import { Button } from "@/components/ui/button";
import type { Person, PlanItem } from "../types";
import { Avatar, MarkButton, Profiles, RINGS } from "./shared";

/** Native modal dialog: it traps focus, closes on Escape and returns focus to the opener. */
export function WhyDialog({ person, steps, onStep, onToggle, onClose }: {
  person: Person;
  steps: PlanItem[];
  onStep: (id: string) => void;
  onToggle: (id: string) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const title = useId();
  const helps = steps.filter((s) => person.helps.includes(s.id));

  useEffect(() => {
    if (!ref.current?.open) ref.current?.showModal();
  }, []);

  return (
    <dialog ref={ref} aria-labelledby={title} onClose={onClose}
      onClick={(e) => e.target === e.currentTarget && e.currentTarget.close()}
      className="m-auto w-[min(520px,calc(100vw-32px))] overscroll-contain rounded-2xl border border-line bg-surface p-0 text-text shadow-2xl backdrop:bg-ink/40">
      <div className="flex flex-col gap-4 p-5">
        <header className="flex items-start gap-3">
          <Avatar person={person} className="size-11" />
          <div className="min-w-0 flex-1">
            <p className="text-[12px] font-extrabold tracking-wide text-muted uppercase">Why this person?</p>
            <h2 id={title} className="text-xl font-extrabold text-ink">{person.name}</h2>
            <p className="text-[13px] text-muted">{person.role} · {RINGS[person.ring]}</p>
          </div>
          <button type="button" aria-label="Close" onClick={() => ref.current?.close()} className="grid size-8 place-items-center rounded-full hover:bg-hover">
            <X aria-hidden className="size-4" />
          </button>
        </header>
        <ol className="grid gap-2 text-sm">
          {person.reasons.map((r, i) => (
            <li key={r} className="flex gap-2.5">
              <span aria-hidden className="grid size-5 shrink-0 place-items-center rounded-full bg-ink text-[12px] font-bold text-white">{i + 1}</span>{r}
            </li>
          ))}
        </ol>
        <div className="grid gap-3 rounded-xl bg-fill p-3.5">
          {helps.length > 0 && (
            <div>
              <h3 className="mb-1.5 text-[12px] font-extrabold tracking-wide text-muted uppercase">Helps with these steps in your goal plan</h3>
              <div className="flex flex-wrap gap-1.5">
                {helps.map((s) => <Button key={s.id} variant="secondary" size="sm" className="border!" onClick={() => onStep(s.id)}>{s.title}</Button>)}
              </div>
            </div>
          )}
          <div>
            <h3 className="mb-1 text-[12px] font-extrabold tracking-wide text-muted uppercase">A good first step</h3>
            <p className="text-sm">{person.firstStep}</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Profiles person={person} />
          <MarkButton person={person} onToggle={onToggle} className="ml-auto" />
        </div>
        <p className="text-xs text-muted">You reach out on their own page. Marking it here only updates your notes. Polaris never messages anyone for you.</p>
      </div>
    </dialog>
  );
}
