"use client";

import { Minus, Plus, Volume2, VolumeX } from "lucide-react";
import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Segmented } from "@/components/ui/segmented";
import { cn } from "@/lib/cn";
import { phaseLabel, timer, useTimer, type Mode } from "./store";

const MODES = [
  { value: "stopwatch", label: "Stopwatch" },
  { value: "countdown", label: "Countdown" },
  { value: "pomodoro", label: "Pomodoro" },
] as const;
const MODE_NAME: Record<Mode, string> = { stopwatch: "Stopwatch", countdown: "Countdown", pomodoro: "Pomodoro" };

export function clock(totalSeconds: number) {
  const h = Math.floor(totalSeconds / 3600);
  const m = Math.floor((totalSeconds % 3600) / 60);
  const s = totalSeconds % 60;
  return `${h ? `${h}:${String(m).padStart(2, "0")}` : m}:${String(s).padStart(2, "0")}`;
}

/** A number with minus and plus buttons; typing works too and is checked when you leave the field. */
function Stepper({ label, value, min, max, unit, onChange, disabled }: {
  label: string; value: number; min: number; max: number; unit?: string; onChange: (n: number) => void; disabled?: boolean;
}) {
  const id = useId();
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    if (draft !== null) { const n = parseInt(draft, 10); if (Number.isFinite(n)) onChange(Math.min(max, Math.max(min, n))); }
    setDraft(null);
  };
  const btn = "grid size-8 shrink-0 place-items-center rounded-full border-2 border-line-strong text-text hover:bg-fill disabled:pointer-events-none disabled:opacity-40";
  return (
    <div className="flex items-center justify-between gap-3">
      <label htmlFor={id} className="text-sm text-text">{label}</label>
      <div className="flex items-center gap-1.5">
        <button type="button" aria-label={`Less ${label.toLowerCase()}`} disabled={disabled || value <= min} onClick={() => onChange(value - 1)} className={btn}><Minus aria-hidden className="size-3.5" /></button>
        <input id={id} type="number" inputMode="numeric" min={min} max={max} disabled={disabled} value={draft ?? value}
          onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === "Enter") commit(); }}
          className="h-8 w-12 rounded-lg bg-fill text-center text-sm font-bold text-ink tabular-nums [appearance:textfield] outline-none focus-visible:ring-2 focus-visible:ring-accent [&::-webkit-inner-spin-button]:appearance-none" />
        <button type="button" aria-label={`More ${label.toLowerCase()}`} disabled={disabled || value >= max} onClick={() => onChange(value + 1)} className={btn}><Plus aria-hidden className="size-3.5" /></button>
        {unit && <span className="w-8 text-xs text-muted">{unit}</span>}
      </div>
    </div>
  );
}

const R = 46;
const C = 2 * Math.PI * R;

function Ring({ progress, tone, children }: { progress: number; tone: string; children: React.ReactNode }) {
  return (
    <div className="relative mx-auto grid size-[108px] place-items-center">
      <svg aria-hidden viewBox="0 0 108 108" className="absolute inset-0 -rotate-90">
        <circle cx="54" cy="54" r={R} fill="none" strokeWidth="6" className="stroke-fill" />
        <circle cx="54" cy="54" r={R} fill="none" strokeWidth="6" strokeLinecap="round" strokeDasharray={C} strokeDashoffset={C * (1 - Math.min(1, Math.max(0, progress)))}
          className={cn("transition-[stroke-dashoffset] duration-1000 ease-linear motion-reduce:transition-none", tone)} />
      </svg>
      <div className="relative text-center">{children}</div>
    </div>
  );
}

export function TimerPanel() {
  const { settings: s, run, seconds, progress, rounds } = useTimer();
  const idle = run.status === "idle";
  const running = run.status === "running";
  const stopwatch = s.mode === "stopwatch";
  const breakTone = run.phase !== "focus";
  const tone = stopwatch || !breakTone ? "stroke-accent" : "stroke-teal";
  const sub = stopwatch ? (running ? "Studying" : "Ready")
    : s.mode === "countdown" ? (idle ? "Countdown" : running ? "Focus" : "Paused")
    : `${phaseLabel(run.phase)}${run.status === "paused" ? " (paused)" : ""}`;
  const roundNote = s.mode === "pomodoro" ? `Round ${run.round} of ${rounds}` : null;
  const set = timer.patch;

  return (
    <div className="grid gap-2.5">
      {idle ? (
        <Segmented label="Timer mode" options={MODES} value={s.mode} onChange={timer.setMode} className="w-full [&>button]:flex-1 [&>button]:justify-center [&>button]:px-1.5" />
      ) : (
        <p className="text-center text-xs font-bold tracking-[0.06em] text-muted uppercase">{MODE_NAME[s.mode]} {running ? "running" : "paused"}</p>
      )}

      <Ring progress={progress} tone={tone}>
        <div className="text-[24px] leading-none font-extrabold text-ink tabular-nums">{clock(seconds)}</div>
        <div className={cn("mt-1 text-xs font-bold", stopwatch || !breakTone ? "text-accent" : "text-teal-ink")}>{sub}</div>
      </Ring>
      {/* under the ring: a third line inside it crowded the circle */}
      {roundNote && <p className="-mt-1 text-center text-xs text-muted">{roundNote}</p>}

      {idle && s.mode === "countdown" && (
        <div className="grid gap-3">
          <div role="group" aria-label="Presets" className="flex justify-center gap-2">
            {[15, 25, 45].map((m) => (
              <button key={m} type="button" aria-pressed={s.countdown === m} onClick={() => set({ countdown: m })}
                className={cn("h-8 flex-1 whitespace-nowrap rounded-full px-2 text-[13px] font-bold", s.countdown === m ? "bg-ink text-white" : "border-2 border-line-strong text-text hover:bg-fill")}>{m} min</button>
            ))}
          </div>
          <Stepper label="Minutes" value={s.countdown} min={1} max={240} onChange={(n) => set({ countdown: n })} />
        </div>
      )}
      {idle && s.mode === "pomodoro" && (
        <div className="grid gap-2.5">
          <Stepper label="Focus" unit="min" value={s.pomodoro.focus} min={1} max={120} onChange={(n) => set({ pomodoro: { ...s.pomodoro, focus: n } })} />
          <Stepper label="Short break" unit="min" value={s.pomodoro.short} min={1} max={60} onChange={(n) => set({ pomodoro: { ...s.pomodoro, short: n } })} />
          <Stepper label="Long break" unit="min" value={s.pomodoro.long} min={1} max={90} onChange={(n) => set({ pomodoro: { ...s.pomodoro, long: n } })} />
          <p className="text-xs text-muted">A long break comes after every 4 focus rounds.</p>
        </div>
      )}
      {idle && stopwatch && <p className="text-center text-xs text-muted">Counts up until you stop. Your time is saved when you stop.</p>}

      <div className="flex items-center justify-center gap-2">
        {running
          ? <Button variant="secondary" size="sm" onClick={timer.pause}>{stopwatch ? "Stop and save" : "Pause"}</Button>
          : <Button variant="accent" size="sm" onClick={timer.start}>{run.status === "paused" ? "Resume" : "Start"}</Button>}
        {!stopwatch && <Button variant="secondary" size="sm" onClick={timer.reset} disabled={idle}>Reset</Button>}
        {!stopwatch && <Button variant="ghost" size="sm" onClick={timer.skip} disabled={idle}>Skip</Button>}
      </div>

      <button type="button" aria-pressed={s.sound} onClick={() => { set({ sound: !s.sound }); if (!s.sound) timer.testBeep(); }}
        className="mx-auto flex h-8 items-center gap-2 rounded-full px-3 text-[13px] font-semibold text-sub hover:bg-hover">
        {s.sound ? <Volume2 aria-hidden className="size-4" /> : <VolumeX aria-hidden className="size-4" />}
        {s.sound ? "Soft beep on" : "Soft beep off"}
      </button>
      {!stopwatch && (
        <p className="-mt-2 text-center text-xs text-muted">
          Beeps when a focus or break period ends.{" "}
          {s.sound && <button type="button" onClick={timer.testBeep} className="font-bold underline underline-offset-2">Test beep</button>}
        </p>
      )}
    </div>
  );
}
