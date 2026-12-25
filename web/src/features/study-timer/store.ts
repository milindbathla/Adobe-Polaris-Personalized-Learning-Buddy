"use client";

import { useSyncExternalStore } from "react";
import { notify, toast } from "@/components/ui/toast";
import { api, requestKey } from "@/lib/api";

/** The study timer's state lives here (a module, not a component) so it survives page navigation. Phases end by
 *  timestamp (endsAt), never by counting ticks, so a sleeping tab catches up correctly. Focus time is saved through
 *  the same /api/study start and stop calls the old stopwatch used. */

export type Mode = "stopwatch" | "countdown" | "pomodoro";
export type Phase = "focus" | "break" | "long";

export interface Settings {
  mode: Mode;
  countdown: number;
  pomodoro: { focus: number; short: number; long: number };
  sound: boolean;
}
export interface Run {
  status: "idle" | "running" | "paused";
  phase: Phase;
  round: number;
  /** When the current phase ends (ms since epoch), while running. */
  endsAt: number;
  /** Time left in the phase, while paused. */
  leftMs: number;
  /** Stopwatch only: when the saved session started (from the server). */
  swStart: string | null;
}
interface Snap { settings: Settings; run: Run; now: number; announce: string }

export const POMODORO_ROUNDS = 4;
const SETTINGS_KEY = "study-timer:settings";
const RUN_KEY = "study-timer:run";

const DEFAULTS: Settings = {
  mode: "pomodoro", countdown: 25,
  pomodoro: { focus: 25, short: 5, long: 15 },
  sound: false,
};
const IDLE: Run = { status: "idle", phase: "focus", round: 1, endsAt: 0, leftMs: 0, swStart: null };

let snap: Snap = { settings: DEFAULTS, run: IDLE, now: 0, announce: "" };
let sessionOpen = false;
let started = false;
let ticker: ReturnType<typeof setInterval> | null = null;
let chain: Promise<void> = Promise.resolve();
let baseTitle: string | null = null;
const listeners = new Set<() => void>();

const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, Math.round(Number.isFinite(n) ? n : lo)));

export function totalRounds(s: Settings) {
  return s.mode === "pomodoro" ? POMODORO_ROUNDS : 1;
}
export function phaseMs(s: Settings, phase: Phase) {
  const min = s.mode === "countdown" ? s.countdown
    : phase === "focus" ? s.pomodoro.focus : phase === "break" ? s.pomodoro.short : s.pomodoro.long;
  return min * 60_000;
}
function nextPhase(s: Settings, r: Run): { phase: Phase; round: number } | null {
  if (s.mode === "pomodoro") {
    if (r.phase === "focus") return { phase: r.round < POMODORO_ROUNDS ? "break" : "long", round: r.round };
    return { phase: "focus", round: r.phase === "long" ? 1 : r.round + 1 };
  }
  return null;
}
export const phaseLabel = (p: Phase) => (p === "focus" ? "Focus" : p === "break" ? "Break" : "Long break");

function save() {
  try {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(snap.settings));
    if (snap.settings.mode !== "stopwatch" && snap.run.status !== "idle") localStorage.setItem(RUN_KEY, JSON.stringify(snap.run));
    else localStorage.removeItem(RUN_KEY);
  } catch { /* private mode: the timer still works, it just forgets */ }
}

function set(next: Partial<Snap>) {
  snap = { ...snap, ...next, now: Date.now() };
  save();
  syncTicker();
  listeners.forEach((l) => l());
}

function syncTicker() {
  const need = snap.run.status === "running";
  if (need && !ticker) ticker = setInterval(tick, 1000);
  if (!need && ticker) { clearInterval(ticker); ticker = null; }
}

function enqueue(fn: () => Promise<void>) {
  chain = chain.then(fn).catch(() => undefined);
}
function startSession() {
  if (sessionOpen) return;
  sessionOpen = true;
  enqueue(async () => {
    try {
      const r = await api<{ session_id: string; started_at: string }>("/api/study", { method: "POST", body: JSON.stringify({ action: "start", requestKey: requestKey("start") }) });
      if (snap.settings.mode === "stopwatch" && snap.run.status === "running") set({ run: { ...snap.run, swStart: r.started_at } });
      window.dispatchEvent(new CustomEvent("study:changed"));
    } catch {
      sessionOpen = false;
      // Stop here: a timer left running would try again every second.
      const { run, settings } = snap;
      if (settings.mode === "stopwatch") set({ run: IDLE });
      else if (run.status === "running" && run.phase === "focus") set({ run: { ...run, status: "paused", leftMs: Math.max(0, run.endsAt - Date.now()) } });
      toast.error("Your study time couldn’t be saved, so the timer is not running. Try again in a moment.");
    }
  });
}
function endSession() {
  if (!sessionOpen) return;
  sessionOpen = false;
  enqueue(async () => {
    try {
      const r = await api<{ minutes: number }>("/api/study", { method: "POST", body: JSON.stringify({ action: "stop", requestKey: requestKey("stop") }) });
      notify(r.minutes >= 1 ? `Saved ${Math.round(r.minutes)} minutes of study.` : "Timer stopped (under a minute, not counted).");
      window.dispatchEvent(new CustomEvent("study:changed"));
      window.dispatchEvent(new CustomEvent("buddy:changed")); // open screens refetch
    } catch { toast.error("Your study time couldn’t be saved."); }
  });
}

/** One audio context for the page. Browsers keep a context silent unless it was started from a click, so it is
 *  created and resumed on Start and on the sound toggle, and reused when a period ends on its own. */
let audio: AudioContext | null = null;
function unlockAudio(): AudioContext | null {
  try {
    const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return null;
    audio ??= new Ctx();
    if (audio.state === "suspended") void audio.resume();
    return audio;
  } catch {
    return null; // no audio available
  }
}
function beep() {
  const ctx = unlockAudio();
  if (!ctx) return;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = "sine";
  osc.frequency.value = 660;
  gain.gain.setValueAtTime(0.0001, ctx.currentTime);
  gain.gain.exponentialRampToValueAtTime(0.2, ctx.currentTime + 0.05);
  gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.7);
  osc.connect(gain).connect(ctx.destination);
  osc.start();
  osc.stop(ctx.currentTime + 0.75);
}
/** A gentle cue at a phase change: a polite announcement, the tab title while hidden, and an optional soft beep. */
function cue(message: string, quiet = false) {
  if (quiet) return set({ announce: message });
  if (snap.settings.sound) beep();
  if (document.hidden) {
    baseTitle ??= document.title;
    document.title = `${message} - ${baseTitle}`;
  }
  set({ announce: message });
}

/** Ends the current phase at time `at` and moves to the next, or finishes. */
function completePhase(at: number, skipped = false) {
  const { settings: s, run } = snap;
  if (run.phase === "focus") endSession();
  const next = nextPhase(s, run);
  if (!next) {
    set({ run: IDLE });
    return cue(s.mode === "countdown" ? "Countdown finished." : "All rounds done. Well done.", skipped);
  }
  const ms = phaseMs(s, next.phase);
  snap = { ...snap, run: { status: "running", phase: next.phase, round: next.round, endsAt: at + ms, leftMs: 0, swStart: null } };
  set({});
  cue(next.phase === "focus" ? `Round ${next.round} of ${totalRounds(s)}: focus.` : `${phaseLabel(next.phase)} time.`, skipped);
}

function tick() {
  const now = Date.now();
  let guard = 0;
  while (snap.settings.mode !== "stopwatch" && snap.run.status === "running" && now >= snap.run.endsAt && guard++ < 50) completePhase(snap.run.endsAt);
  if (snap.run.status === "running" && snap.settings.mode !== "stopwatch" && snap.run.phase === "focus") startSession();
  set({});
}

/** Load the saved choices and the server's running session. Safe to call more than once. */
export function initStudyTimer() {
  if (started || typeof window === "undefined") return;
  started = true;
  let settings = DEFAULTS;
  let run = IDLE;
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (raw) {
      const p = JSON.parse(raw) as Partial<Settings>;
      settings = {
        mode: ["stopwatch", "countdown", "pomodoro"].includes(p.mode as string) ? (p.mode as Mode) : DEFAULTS.mode,
        countdown: clamp(p.countdown ?? DEFAULTS.countdown, 1, 240),
        pomodoro: {
          focus: clamp(p.pomodoro?.focus ?? 25, 1, 120), short: clamp(p.pomodoro?.short ?? 5, 1, 60), long: clamp(p.pomodoro?.long ?? 15, 1, 90),
        },
        sound: p.sound === true,
      };
    }
    const saved = localStorage.getItem(RUN_KEY);
    if (saved && settings.mode !== "stopwatch") {
      const r = JSON.parse(saved) as Run;
      if (r && (r.status === "running" || r.status === "paused") && ["focus", "break", "long"].includes(r.phase)) run = { ...IDLE, ...r, swStart: null };
    }
  } catch { /* ignore a bad saved value */ }
  snap = { ...snap, settings, run };
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && baseTitle !== null) { document.title = baseTitle; baseTitle = null; }
    tick();
  });
  set({});
  // A session running on the server (started here before a reload, or on another device) shows up as the stopwatch.
  api<{ running: { session_id: string; started_at: string } | null }>("/api/study?period=week").then((r) => {
    if (r.running) {
      sessionOpen = true;
      if (snap.run.status === "idle" || snap.settings.mode === "stopwatch") {
        snap = { ...snap, settings: { ...snap.settings, mode: "stopwatch" } };
        set({ run: { ...IDLE, status: "running", swStart: r.running.started_at } });
      }
    } else if (snap.settings.mode === "stopwatch" && snap.run.status === "running") set({ run: IDLE });
    tick();
  }).catch(() => tick());
}

export const timer = {
  testBeep() { beep(); },
  setMode(mode: Mode) { if (snap.run.status === "idle") set({ settings: { ...snap.settings, mode } }); },
  patch(p: Partial<Pick<Settings, "countdown" | "pomodoro" | "sound">>) {
    const s = { ...snap.settings, ...p };
    s.countdown = clamp(s.countdown, 1, 240);
    s.pomodoro = { focus: clamp(s.pomodoro.focus, 1, 120), short: clamp(s.pomodoro.short, 1, 60), long: clamp(s.pomodoro.long, 1, 90) };
    set({ settings: s });
  },
  start() {
    const { settings: s, run } = snap;
    if (run.status === "running") return;
    if (s.sound) unlockAudio();
    if (s.mode === "stopwatch") {
      set({ run: { ...IDLE, status: "running", swStart: new Date().toISOString() } });
      return startSession();
    }
    const now = Date.now();
    if (run.status === "paused") set({ run: { ...run, status: "running", endsAt: now + run.leftMs } });
    else set({ run: { ...IDLE, status: "running", phase: "focus", round: 1, endsAt: now + phaseMs(s, "focus") }, announce: "" });
    if (snap.run.phase === "focus") startSession();
  },
  /** Stopwatch: stops and saves. Other modes: pauses (a paused focus period is saved, resuming starts a new session). */
  pause() {
    const { settings: s, run } = snap;
    if (run.status !== "running") return;
    if (s.mode === "stopwatch") { endSession(); return set({ run: IDLE }); }
    if (run.phase === "focus") endSession();
    set({ run: { ...run, status: "paused", leftMs: Math.max(0, run.endsAt - Date.now()) } });
  },
  reset() {
    if (snap.run.status === "idle") return;
    endSession();
    set({ run: IDLE, announce: "" });
  },
  skip() {
    if (snap.settings.mode === "stopwatch" || snap.run.status === "idle") return;
    completePhase(Date.now(), true);
    if (snap.run.phase === "focus" && snap.run.status === "running") startSession();
  },
};

export interface FocusTimerAction {
  type: "focus_timer";
  action: "start" | "pause" | "resume" | "stop" | "skip" | "configure";
  mode?: Mode;
  minutes?: number;
  short_break_minutes?: number;
  long_break_minutes?: number;
  sound?: boolean;
  session_synced?: boolean;
  started_at?: string;
  saved_minutes?: number;
}

export function getStudyTimerContext() {
  const { settings, run, now } = snap;
  const stopwatch = settings.mode === "stopwatch";
  const total = stopwatch ? 0 : phaseMs(settings, run.phase);
  const leftMs = run.status === "idle" ? total : run.status === "paused" ? run.leftMs : Math.max(0, run.endsAt - now);
  const elapsedMs = stopwatch && run.swStart ? Math.max(0, now - Date.parse(run.swStart)) : 0;
  return {
    mode: settings.mode,
    status: run.status,
    phase: run.phase,
    round: run.round,
    remaining_seconds: stopwatch ? null : Math.ceil(leftMs / 1000),
    elapsed_seconds: stopwatch ? Math.floor(elapsedMs / 1000) : null,
    countdown: settings.countdown,
    pomodoro: settings.pomodoro,
    sound: settings.sound,
  };
}

function nextSettingsFromAction(cmd: FocusTimerAction): Settings {
  const cur = snap.settings;
  const mode: Mode = cmd.mode && ["stopwatch", "countdown", "pomodoro"].includes(cmd.mode) ? cmd.mode : cur.mode;
  const countdown = cmd.minutes !== undefined && mode === "countdown" ? clamp(cmd.minutes, 1, 240) : cur.countdown;
  const pomodoro = {
    focus: cmd.minutes !== undefined && mode === "pomodoro" ? clamp(cmd.minutes, 1, 120) : cur.pomodoro.focus,
    short: cmd.short_break_minutes !== undefined ? clamp(cmd.short_break_minutes, 1, 60) : cur.pomodoro.short,
    long: cmd.long_break_minutes !== undefined ? clamp(cmd.long_break_minutes, 1, 90) : cur.pomodoro.long,
  };
  const sound = typeof cmd.sound === "boolean" ? cmd.sound : cur.sound;
  return { mode, countdown, pomodoro, sound };
}

function finishSyncedSession(savedMinutes?: number) {
  sessionOpen = false;
  if (typeof savedMinutes === "number") {
    notify(savedMinutes >= 1 ? `Saved ${Math.round(savedMinutes)} minutes of study.` : "Timer stopped (under a minute, not counted).");
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("study:changed"));
    window.dispatchEvent(new CustomEvent("buddy:changed"));
  }
}

export function applyFocusTimerActions(actions?: unknown[]) {
  if (!Array.isArray(actions)) return;
  for (const raw of actions) {
    if (!raw || typeof raw !== "object" || (raw as { type?: unknown }).type !== "focus_timer") continue;
    const cmd = raw as FocusTimerAction;
    if (cmd.action === "configure") {
      const next = nextSettingsFromAction(cmd);
      set({ settings: snap.run.status === "idle" ? next : { ...next, mode: snap.settings.mode } });
      continue;
    }
    if (cmd.action === "start") {
      const next = nextSettingsFromAction(cmd);
      if (next.sound) unlockAudio();
      if (next.mode === "stopwatch") {
        set({ settings: next, run: { ...IDLE, status: "running", swStart: cmd.started_at ?? new Date().toISOString() }, announce: "" });
      } else {
        const now = Date.now();
        set({ settings: next, run: { ...IDLE, status: "running", phase: "focus", round: 1, endsAt: now + phaseMs(next, "focus") }, announce: "" });
      }
      if (cmd.session_synced) {
        sessionOpen = true;
        if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("study:changed"));
      } else {
        startSession();
      }
      continue;
    }
    if (cmd.action === "pause") {
      const { settings: s, run } = snap;
      if (run.status !== "running") continue;
      if (s.mode === "stopwatch") {
        set({ run: IDLE });
      } else {
        set({ run: { ...run, status: "paused", leftMs: Math.max(0, run.endsAt - Date.now()) } });
      }
      if (cmd.session_synced) finishSyncedSession(cmd.saved_minutes);
      else if (s.mode === "stopwatch" || run.phase === "focus") endSession();
      continue;
    }
    if (cmd.action === "resume") {
      const { settings: s, run } = snap;
      if (run.status !== "paused" || s.mode === "stopwatch") continue;
      set({ run: { ...run, status: "running", endsAt: Date.now() + run.leftMs } });
      if (run.phase === "focus") {
        if (cmd.session_synced) {
          sessionOpen = true;
          if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("study:changed"));
        } else {
          startSession();
        }
      }
      continue;
    }
    if (cmd.action === "stop") {
      if (snap.run.status !== "idle") set({ run: IDLE, announce: "" });
      if (cmd.session_synced) finishSyncedSession(cmd.saved_minutes);
      else endSession();
      continue;
    }
    if (cmd.action === "skip") {
      timer.skip();
    }
  }
}

export function useTimer() {
  const s = useSyncExternalStore(
    (l) => { listeners.add(l); return () => { listeners.delete(l); }; },
    () => snap,
    () => snap,
  );
  /** Seconds shown on the clock: elapsed for the stopwatch, remaining otherwise. */
  const { settings, run, now } = s;
  const clockNow = now;
  const stopwatch = settings.mode === "stopwatch";
  const total = stopwatch ? 0 : phaseMs(settings, run.phase);
  const leftMs = run.status === "idle" ? total : run.status === "paused" ? run.leftMs : Math.max(0, run.endsAt - clockNow);
  const elapsedMs = stopwatch && run.swStart ? Math.max(0, clockNow - Date.parse(run.swStart)) : 0;
  const seconds = stopwatch ? Math.floor(elapsedMs / 1000) : Math.ceil(leftMs / 1000);
  const progress = stopwatch ? (run.status === "running" ? (seconds % 60) / 60 : 0) : total ? 1 - leftMs / total : 0;
  return { settings, run, announce: s.announce, seconds, progress, rounds: totalRounds(settings) };
}
