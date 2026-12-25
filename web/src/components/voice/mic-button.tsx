"use client";

import { Loader2, Mic, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useStoredChoice } from "@/features/settings/use-stored-choice";
import { cn } from "@/lib/cn";
import { EqBars } from "./eq-bars";
import { MicrophoneOff, startRecording, transcribe, type Recording } from "@/lib/voice";

const MAX_SECONDS = 60;
/** Rough transcripts while recording. The first waits longer: Whisper can stall for seconds on a second of audio. */
const FIRST_PARTIAL_MS = 3500;
const PARTIAL_MS = 2000;

/** Press to talk, press again to stop. Rough words show while recording; the final words are handed back for the
 *  student to check, and nothing is sent for them.
 *  Renders the button and a status line, so put it in a wrapping flex or grid parent. */
export function MicButton({ onText, terms, label = "Speak your message", showLabel }: {
  onText: (text: string) => void;
  terms?: string[];
  label?: string;
  showLabel?: boolean;
}) {
  const [state, setState] = useState<"idle" | "starting" | "recording" | "working">("idle");
  const [problem, setProblem] = useState("");
  const [heard, setHeard] = useState("");
  const recording = useRef<Recording | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const partialTimer = useRef<number | undefined>(undefined);
  const gone = useRef(false);
  const [speech] = useStoredChoice("speech-to-text", "on");

  useEffect(() => {
    gone.current = false;
    return () => {
      gone.current = true;
      window.clearTimeout(timer.current);
      window.clearTimeout(partialTimer.current);
      recording.current?.cancel();
      recording.current = null;
    };
  }, []);

  /** Rewrite everything said so far, then schedule the next pass: never two at once. */
  function partial(r: Recording, wait = PARTIAL_MS) {
    partialTimer.current = window.setTimeout(async () => {
      try {
        const wav = await r.soFar();
        // No vocabulary hints here: with only a second or two of audio they can stall Whisper for several seconds.
        const text = wav && recording.current === r ? await transcribe(wav) : "";
        if (text && recording.current === r) setHeard(text);
      } catch {
        // A rough pass may fail; the final one after Stop reports any real problem.
      }
      if (recording.current === r) partial(r);
    }, wait);
  }

  async function start() {
    setProblem("");
    setHeard("");
    setState("starting");
    try {
      const r = await startRecording();
      if (gone.current) return r.cancel();
      recording.current = r;
      timer.current = window.setTimeout(stop, MAX_SECONDS * 1000);
      setState("recording");
      partial(r, FIRST_PARTIAL_MS);
    } catch (e) {
      setProblem(e instanceof MicrophoneOff ? "The microphone is off. Turn it on in Settings > Privacy control."
        : e instanceof Error && e.name === "NotAllowedError"
        ? "Microphone permission was denied. Allow it in your browser, or type instead."
        : "No microphone could be started. You can type instead.");
      setState("idle");
    }
  }

  async function stop() {
    const r = recording.current;
    if (!r) return;
    recording.current = null;
    window.clearTimeout(timer.current);
    window.clearTimeout(partialTimer.current);
    setState("working");
    try {
      const text = await transcribe(await r.stop(), terms);
      if (gone.current) return;
      if (text) onText(text);
      else setProblem("No words were heard. Try again, closer to the microphone.");
    } catch (e) {
      setProblem(e instanceof Error && "detail" in e && e.detail ? String(e.detail) : "That recording couldn't be read. Try again.");
    }
    if (gone.current) return;
    setHeard("");
    setState("idle");
  }

  // Settings > Experience > Speech to text: off hides the button (a recording already running can still be stopped).
  if (speech !== "on" && state === "idle") return null;
  const on = state === "recording";
  const name = on ? "Stop recording" : state === "working" ? "Writing down your words" : label;
  const Icon = on ? Square : state === "working" ? Loader2 : Mic;
  return (
    <>
      <button type="button" onClick={on ? stop : start} disabled={state === "starting" || state === "working"} aria-label={name} title={name}
        className={cn("flex h-11 shrink-0 items-center justify-center gap-2 rounded-full border text-sm font-bold disabled:opacity-50",
          showLabel ? "px-4" : "w-11",
          on ? "mic-live border-text bg-text text-white" : "border-line-strong bg-surface text-text hover:bg-fill")}>
        <Icon aria-hidden className={cn("size-4", state === "working" && "motion-safe:animate-spin")} />
        {showLabel && <span aria-hidden>{on ? "Stop" : state === "working" ? "Writing…" : "Answer by voice"}</span>}
      </button>
      <p role="status" className={cn("order-last basis-full text-[13px] empty:hidden", problem ? "text-[#d73220]" : "text-muted")}>
        {on && <EqBars on count={7} className="mr-2 h-3.5 align-middle" />}
        {on ? "Recording. Press stop when you finish (one minute at most)." : state === "working" ? "Writing down your words…" : problem}
      </p>
      {/* Not a live region: a screen reader would repeat the growing sentence every few seconds. */}
      {heard && <p className="order-last basis-full text-sm text-ink">Heard so far: {heard}</p>}
    </>
  );
}
