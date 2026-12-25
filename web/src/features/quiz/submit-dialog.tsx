"use client";

import { Button } from "@/components/ui/button";
import { InlineAlert } from "@/components/ui/alert";

interface Props {
  answered: number;
  total: number;
  timeUp: boolean;
  pending: boolean;
  failed: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

/** Mounted only while open; the native dialog handles focus trapping and Escape. */
export function SubmitDialog({ answered, total, timeUp, pending, failed, onCancel, onConfirm }: Props) {
  return (
    <dialog ref={(el) => { if (el && !el.open) el.showModal(); }} aria-labelledby="submit-title"
      onCancel={(e) => { e.preventDefault(); if (!timeUp && !pending) onCancel(); }}
      // Browsers may close on a repeated Escape despite preventDefault; keep state and dialog in step.
      onClose={(e) => { if (timeUp || pending) e.currentTarget.showModal(); else onCancel(); }}
      className="m-auto w-[min(420px,calc(100vw-32px))] overscroll-contain rounded-2xl bg-surface p-6 text-text shadow-xl backdrop:bg-black/40">
      <h2 id="submit-title" className="text-[22px] font-extrabold text-ink">{timeUp ? "Time's up" : "Submit quiz?"}</h2>
      <p className="mt-2 text-sm text-sub">
        You have answered {answered} of {total} {total === 1 ? "question" : "questions"}.{!timeUp && " You can’t change answers after submitting."}
      </p>
      {failed && <InlineAlert tone="error" className="mt-3" title="Couldn’t submit">Your answers are kept. Check your connection and try again.</InlineAlert>}
      <div className="mt-5 flex justify-end gap-2">
        {!timeUp && <Button variant="secondary" onClick={onCancel} disabled={pending}>Keep working</Button>}
        <Button variant="accent" onClick={onConfirm} disabled={pending}>{pending ? "Submitting…" : failed ? "Try again" : "Submit"}</Button>
      </div>
    </dialog>
  );
}
