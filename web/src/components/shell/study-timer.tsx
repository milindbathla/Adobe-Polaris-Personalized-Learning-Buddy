"use client";

import { ToggleLabel } from "@/components/ui/toggle-label";
import { Square, Timer } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { clock, TimerPanel } from "@/features/study-timer/panel";
import { initStudyTimer, phaseLabel, useTimer } from "@/features/study-timer/store";
import { cn } from "@/lib/cn";

/** PROG-005: the study timer. Three modes (stopwatch, countdown, pomodoro) in a popover; the pill shows what is
 *  running. Focus time is saved through the same /api/study start and stop calls as before (see features/study-timer). */
export function StudyTimer() {
  const { settings, run, seconds, announce } = useTimer();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const pill = useRef<HTMLButtonElement>(null);

  useEffect(() => { initStudyTimer(); }, []);
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); pill.current?.focus(); } };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  const active = run.status !== "idle";
  const stopwatch = settings.mode === "stopwatch";
  const breaking = !stopwatch && run.phase !== "focus";
  const label = !active ? "Focus" : stopwatch ? clock(seconds) : `${run.status === "paused" ? "Paused" : phaseLabel(run.phase)} ${clock(seconds)}`;
  return (
    <div ref={box} className="relative">
      <button ref={pill} type="button" data-timer-on={active || undefined} aria-expanded={open} aria-haspopup="dialog" onClick={() => setOpen(!open)}
        aria-label={active ? `Focus timer, ${label}` : open ? "Close the focus timer" : "Open the focus timer"}
        className={cn("flex h-10 shrink-0 items-center gap-2 rounded-full px-3.5 text-sm font-bold whitespace-nowrap",
          // on a phone a running pill drops its icon, and the top bar drops the app's name (data-timer-on), to make room
          active && "max-sm:px-2.5 max-sm:[&>svg]:hidden",
          !active ? "bg-fill text-ink hover:bg-hover" : breaking ? "bg-teal-ink text-white" : stopwatch ? "bg-text text-white" : "bg-accent text-white")}>
        {/* a running timer keeps showing its time */}
        {active ? <>{run.status === "running" ? <Square aria-hidden className="size-3.5 fill-current" /> : <Timer aria-hidden className="size-4" />}<span className="tabular-nums">{label}</span></>
          : <ToggleLabel open={open} close="Close"><Timer aria-hidden className="size-4" /><span className="hidden sm:inline">Focus</span></ToggleLabel>}
      </button>
      {open && (
        <div role="dialog" aria-label="Focus timer" className="fixed inset-x-3 top-[68px] z-50 rounded-2xl border border-line bg-surface p-3 shadow-[0_12px_32px_rgb(0_0_0/0.16)] sm:absolute sm:inset-x-auto sm:top-12 sm:right-0 sm:w-[288px]">
          <TimerPanel />
        </div>
      )}
      <div aria-live="polite" role="status" className="sr-only">{announce}</div>
    </div>
  );
}
