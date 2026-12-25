"use client";

import { Loader2, Mic, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { LivingOrb } from "@/components/buddy/living-orb";
import { cn } from "@/lib/cn";
import { startRecording, transcribe, type Recording } from "@/lib/voice";

const MAX_SECONDS = 60;

/** The voice-first answer area: a quiet stage, calm rings while Buddy listens, one big mic button at the bottom.
 *  The words come back as text for the caller to keep; there is no form here. */
export function VoiceStage({ terms, onText, onTypeInstead }: {
  terms?: string[];
  onText: (text: string) => void;
  onTypeInstead: () => void;
}) {
  const [state, setState] = useState<"idle" | "starting" | "listening" | "working">("idle");
  const [problem, setProblem] = useState("");
  const [seconds, setSeconds] = useState(0);
  const recording = useRef<Recording | null>(null);
  const gone = useRef(false);

  useEffect(() => {
    gone.current = false;
    return () => {
      gone.current = true;
      recording.current?.cancel();
      recording.current = null;
    };
  }, []);

  useEffect(() => {
    if (state !== "listening") return;
    const t = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(t);
  }, [state]);

  async function stop() {
    const r = recording.current;
    if (!r) return;
    recording.current = null;
    setState("working");
    try {
      const text = await transcribe(await r.stop(), terms);
      if (gone.current) return;
      if (text) onText(text);
      else setProblem("No words were heard. Try again, closer to the microphone.");
    } catch (e) {
      setProblem(e instanceof Error && "detail" in e && e.detail ? String(e.detail) : "That recording couldn't be read. Try again.");
    }
    if (!gone.current) setState("idle");
  }

  async function start() {
    setProblem("");
    setState("starting");
    try {
      const r = await startRecording();
      if (gone.current) return r.cancel();
      recording.current = r;
      setSeconds(0);
      setState("listening");
      window.setTimeout(() => { if (recording.current === r) void stop(); }, MAX_SECONDS * 1000);
    } catch (e) {
      setProblem(e instanceof Error && e.name === "NotAllowedError"
        ? "Microphone permission was denied. Allow it in your browser, or type instead."
        : "No microphone could be started. You can type instead.");
      setState("idle");
    }
  }

  const listening = state === "listening";
  const status = listening ? "Listening…" : state === "working" ? "Writing down your words…" : state === "starting" ? "Starting the microphone…" : "Tap the mic and explain it in your own words";
  const mm = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

  return (
    <div className="flex flex-1 flex-col items-center justify-end gap-5 rounded-[20px] border border-line bg-surface px-4 pt-10 pb-6">
      <LivingOrb state={listening ? "listening" : state === "working" ? "thinking" : "idle"} className="my-6" />
      <p role="status" className={cn("text-center text-lg font-bold", problem ? "text-[#d73220]" : "text-ink")}>{problem || status}</p>
      {listening && <p className="-mt-3 text-sm text-muted tabular-nums">{mm} · one minute at most</p>}
      <button type="button" onClick={listening ? stop : start} disabled={state === "starting" || state === "working"}
        aria-label={listening ? "Stop and use what I said" : "Start answering by voice"}
        className={cn("grid size-[72px] place-items-center rounded-full text-white shadow-[0_8px_24px_rgba(0,0,0,0.18)] disabled:opacity-50", listening ? "bg-[#d73220]" : "bg-ink hover:bg-[#3a3d42]")}>
        {listening ? <Square aria-hidden className="size-6 fill-current" /> : state === "working" ? <Loader2 aria-hidden className="size-7 motion-safe:animate-spin" /> : <Mic aria-hidden className="size-7" />}
      </button>
      <button type="button" onClick={onTypeInstead} className="text-sm font-semibold text-muted hover:text-ink hover:underline">Type instead</button>
    </div>
  );
}
