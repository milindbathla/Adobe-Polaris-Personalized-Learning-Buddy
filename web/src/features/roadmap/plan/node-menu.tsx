"use client";

import { CalendarDays, Check, MoreHorizontal, Trash2 } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { useEffect, useId, useRef, useState } from "react";
import { notify } from "@/components/ui/toast";
import { askBuddy } from "@/lib/buddy";
import { Drawer } from "@/components/ui/drawer";
import { afterWrite, MoveEventForm } from "@/features/timeline/event-form";
import { cn } from "@/lib/cn";
import { ASSISTANT_NAME } from "@/lib/constants";
import type { PlanItem } from "../types";
import type { PlanHistory } from "./use-plan-history";

const ICON = "grid size-6 place-items-center rounded-full border border-line bg-surface text-sub hover:bg-fill";

/** The sparkle and "more" buttons on a step. `dark` is for the highlighted card. */
export function NodeMenu({ item, history, up, onOpenChange }: {
  item: PlanItem;
  history: PlanHistory;
  up?: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();
  useEffect(() => {
    onOpenChange(open);
    if (!open) return;
    root.current?.querySelector<HTMLButtonElement>("ul button:not(:disabled)")?.focus();
    const outside = (e: PointerEvent) => !root.current?.contains(e.target as Node) && setOpen(false);
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open, onOpenChange]);

  function run(action: () => void) {
    setOpen(false);
    trigger.current?.focus();
    // From the full-screen map: the drawers and Ask Buddy are outside that element.
    if (document.fullscreenElement) void document.exitFullscreen();
    action();
  }

  const [moving, setMoving] = useState(false);
  const ask = (text: string) => askBuddy({ text, screen: "PLAN", selectedRef: item.courseCode ?? item.recId });
  const actions = [
    { label: `Ask ${ASSISTANT_NAME} to change`, icon: BuddyMark, run: () => ask(`I want to change “${item.title}” in my plan.`) },
    // Recommended study items sit on the calendar and can be moved there (a moved block is kept by the planner).
    { label: "Change dates", icon: CalendarDays, run: () => (item.eventId ? setMoving(true) : notify("Only study items on your calendar can be moved. Courses follow the term.")) },
    {
      label: "Mark as done", icon: Check, disabled: item.progress === 100,
      run: () => history.markDone(item.id),
    },
    { label: "Remove", icon: Trash2, run: () => void history.remove(item.id) },
  ];

  return (
    <div ref={root} className="relative flex shrink-0 gap-1"
      onKeyDown={(e) => {
        if (!open || e.key !== "Escape") return;
        e.stopPropagation();
        run(() => {});
      }}
      onBlur={(e) => e.relatedTarget && !e.currentTarget.contains(e.relatedTarget) && setOpen(false)}>
      <button type="button" aria-label={`Ask ${ASSISTANT_NAME} about ${item.title}`} onClick={() => { if (document.fullscreenElement) void document.exitFullscreen(); ask(`Tell me about “${item.title}” in my plan.`); }} className={ICON}>
        <BuddyMark aria-hidden className="size-3" />
      </button>
      <button ref={trigger} type="button" aria-label={`Options for ${item.title}`} aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => setOpen((o) => !o)} className={ICON}>
        <MoreHorizontal aria-hidden className="size-3.5" />
      </button>
      {open && (
        <ul id={id} className={cn("absolute right-0 z-30 w-48 rounded-xl border border-line bg-surface p-1 text-text shadow-lg", up ? "bottom-7" : "top-7")}>
          {actions.map((a) => (
            <li key={a.label}>
              <button type="button" disabled={a.disabled} onClick={() => run(a.run)}
                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] font-semibold hover:bg-fill disabled:opacity-40">
                <a.icon aria-hidden className="size-3.5" />{a.label}
              </button>
            </li>
          ))}
        </ul>
      )}
      {moving && item.eventId && (
        <Drawer title={`Move “${item.title}”`} subtitle="Pick a new day and time; Polaris keeps the block where you put it." onClose={() => setMoving(false)}>
          <MoveEventForm eventId={item.eventId} start={new Date(item.start)} end={new Date(item.end)} onCancel={() => setMoving(false)}
            onDone={(r) => { setMoving(false); afterWrite("Moved. Polaris will keep this block where you put it.", r, history.reload); }} />
        </Drawer>
      )}
    </div>
  );
}
