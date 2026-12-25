"use client";

import { CalendarClock, CalendarPlus, ChevronDown, ClipboardList, FileCheck, GraduationCap, Plus } from "lucide-react";
import { useRef } from "react";
import { Button } from "@/components/ui/button";
import { ToggleLabel } from "@/components/ui/toggle-label";
import { cn } from "@/lib/cn";

const KINDS = [
  { kind: "class", name: "Add class", desc: "Weekly lecture, tutorial or lab times.", Icon: GraduationCap },
  { kind: "slots", name: "Free slots", desc: "When you can study each week.", Icon: CalendarClock },
  { kind: "assignment", name: "Add assignment", desc: "Something with a deadline.", Icon: ClipboardList },
  { kind: "exam", name: "Add exam", desc: "A test, quiz or end-sem.", Icon: FileCheck },
  { kind: "event", name: "Add other event", desc: "Career, campus or personal.", Icon: CalendarPlus },
] as const;

export type AddKind = (typeof KINDS)[number]["kind"];

/** The one way to add things to the timeline. The dashboard's Add button lands here with it open.
 *  `classNote`: set while a course still has no class times; the button glows and the class row says so. */
export function AddMenu({ open, onOpenChange, onPick, classNote }: { open: boolean; onOpenChange: (open: boolean) => void; onPick: (kind: AddKind) => void; classNote?: string }) {
  const root = useRef<HTMLDivElement>(null);
  function escape(e: React.KeyboardEvent) {
    if (e.key !== "Escape" || !open) return;
    onOpenChange(false);
    root.current?.querySelector("button")?.focus();
  }
  return (
    <div ref={root} className="relative" onKeyDown={escape}>
      <Button variant="accent" size="sm" className={cn("relative z-30 h-[34px]!", classNote && !open && "class-glow")} title={classNote}
        aria-haspopup="menu" aria-expanded={open} onClick={() => onOpenChange(!open)}>
        <ToggleLabel open={open} close="Close"><Plus aria-hidden className="size-4" />Add<ChevronDown aria-hidden className="size-3.5" /></ToggleLabel>
      </Button>
      {open && (
        <>
          <button type="button" aria-label="Close menu" tabIndex={-1} onClick={() => onOpenChange(false)} className="fixed inset-0 z-20 cursor-default" />
          <div role="menu" aria-label="Add to timeline" className="absolute top-11 right-0 z-30 flex w-[272px] flex-col gap-0.5 rounded-2xl border border-line bg-surface p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.16)]">
            {KINDS.map(({ kind, name, desc, Icon }, i) => (
              <button key={kind} type="button" role="menuitem" autoFocus={i === 0} onClick={() => onPick(kind)}
                className="flex items-center gap-3 rounded-xl p-2.5 text-left hover:bg-fill focus-visible:bg-fill">
                <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-[11px] bg-fill text-text"><Icon className="size-[18px]" /></span>
                <span className="flex min-w-0 flex-col">
                  <b className="text-sm text-ink">{name}</b>
                  <span className="text-xs text-muted">{kind === "class" && classNote ? classNote : desc}</span>
                </span>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
