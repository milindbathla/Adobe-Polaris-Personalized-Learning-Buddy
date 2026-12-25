"use client";

import { Check, Plus, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { ProgressBar } from "@/components/ui/progress";
import { notify, notifyUndo } from "@/components/ui/toast";
import { cn } from "@/lib/cn";
import type { Deliverable } from "@/types/core";
import { SectionTitle } from "../shared/ui";

/** A line is edited locally and saved once, on leaving it or Enter; a cleared line goes back to what was saved. */
function DeliverableText({ text, onCommit, className }: { text: string; onCommit: (text: string) => void; className: string }) {
  const [draft, setDraft] = useState(text);
  const [saved, setSaved] = useState(text);
  if (saved !== text) { setSaved(text); setDraft(text); }  // the list changed underneath this line
  function commit() {
    const next = draft.trim();
    if (!next) setDraft(text);
    else if (next !== text) onCommit(next);
  }
  return (
    <input aria-label="Deliverable" name="deliverable" autoComplete="off" maxLength={120} value={draft} className={className}
      onChange={(e) => setDraft(e.target.value)} onBlur={commit}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === "Escape") commit(); }} />
  );
}

export function Deliverables({ deliverables, onChange }: {
  deliverables: Deliverable[];
  onChange: (deliverables: Deliverable[]) => void;
}) {
  const [draft, setDraft] = useState("");
  const done = deliverables.filter((d) => d.done).length;
  const line = `${done} of ${deliverables.length} done`;
  const update = (id: string, patch: Partial<Deliverable>) =>
    onChange(deliverables.map((d) => (d.id === id ? { ...d, ...patch } : d)));

  // Ticking off: the tick draws and the box pulses once (`fresh`), the counter bumps (`bumps` re-keys it).
  const [fresh, setFresh] = useState<string | null>(null);
  const [bumps, setBumps] = useState(0);
  const latest = useRef(deliverables);
  useEffect(() => { latest.current = deliverables; }, [deliverables]);
  function toggle(d: Deliverable) {
    update(d.id, { done: !d.done });
    setFresh(d.done ? null : d.id);
    setBumps((n) => n + 1);
    if (!d.done) {
      notifyUndo(`Ticked off “${d.text}”.`, () => {
        // Only if it is still ticked; the list may have changed in the meantime.
        if (latest.current.find((x) => x.id === d.id)?.done) onChange(latest.current.map((x) => (x.id === d.id ? { ...x, done: false } : x)));
      });
    }
  }

  function add(e: React.FormEvent) {
    e.preventDefault();
    if (deliverables.length >= 20) return notify("An assignment holds up to 20 deliverables.");
    const id = `new-${Math.random().toString(36).slice(2, 9)}`;
    onChange([...deliverables, { id, text: draft.trim() || "New deliverable", done: false }]);
    setDraft("");
  }

  return (
    <section>
      <SectionTitle aside={<span key={bumps} className={cn(bumps > 0 && "bump inline-block")}>{line}</span>}>DELIVERABLES</SectionTitle>
      <ProgressBar value={deliverables.length ? (done / deliverables.length) * 100 : 0} label={line} className="my-2" />
      {!deliverables.length && <p className="py-2 text-sm text-muted">No deliverables yet. Add one below.</p>}
      <ul>
        {deliverables.map((d) => (
          <li key={d.id} className={cn("flex items-center gap-3 border-b border-fill py-1.5 transition-opacity duration-300 ease-[cubic-bezier(.2,.7,.3,1)]", d.done && "opacity-70")}>
            <button type="button" role="checkbox" aria-checked={d.done} aria-label={`Done: ${d.text}`}
              onClick={() => toggle(d)}
              className={cn("grid size-[22px] shrink-0 place-items-center rounded-md transition-colors duration-200",
                d.done ? "bg-text text-white" : "border-[1.5px] border-faint text-transparent", fresh === d.id && "ring-pulse")}>
              <Check className={cn("size-3.5", fresh === d.id && "tick-draw")} />
            </button>
            <DeliverableText text={d.text} onCommit={(text) => update(d.id, { text })}
              className={cn("h-[34px] min-w-0 flex-1 rounded-lg border border-transparent px-2 text-[15px] transition-colors duration-300 hover:border-line focus:border-line",
                d.done ? "text-muted line-through" : "text-ink")} />
            {d.done && <span className="text-xs text-muted">Done</span>}
            <button type="button" aria-label={`Remove ${d.text}`} onClick={() => onChange(deliverables.filter((x) => x.id !== d.id))}
              className="grid size-7 shrink-0 place-items-center rounded-full text-[#a8a8a8] hover:bg-hover">
              <X className="size-4" />
            </button>
          </li>
        ))}
      </ul>
      <form onSubmit={add} className="flex items-center gap-3 py-2">
        <span className="size-[22px] shrink-0 rounded-md border-[1.5px] border-dashed border-disabled" />
        <input aria-label="Add a deliverable" name="new-deliverable" autoComplete="off" maxLength={120} placeholder="Add a deliverable, press Enter" value={draft}
          onChange={(e) => setDraft(e.target.value)}
          className="h-9 min-w-0 flex-1 rounded-[10px] border-[1.5px] border-line px-3 text-sm text-ink" />
        <Button variant="accent" type="submit" size="sm" className="h-9"><Plus className="size-4" />Add</Button>
      </form>
      <p className="text-xs text-muted">Click any line to edit it. Tick the box when it&apos;s done.</p>
    </section>
  );
}
