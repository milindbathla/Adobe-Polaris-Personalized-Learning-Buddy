"use client";

import { Volume2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { notify } from "@/components/ui/toast";
import { speech } from "@/lib/voice";
import { EqBars } from "./eq-bars";

// Only one voice at a time: starting a new one stops the last.
let stopCurrent: (() => void) | null = null;

/** Reads a piece of text aloud with the local voice. */
export function ListenButton({ text, label = "Listen" }: { text: string; label?: string }) {
  const [state, setState] = useState<"idle" | "loading" | "playing">("idle");
  const stop = useRef<(() => void) | null>(null);

  useEffect(() => () => stop.current?.(), []);

  async function play() {
    stopCurrent?.();
    let cancelled = false;
    let audio: HTMLAudioElement | null = null;
    let url = "";
    const end = () => {
      cancelled = true;
      audio?.pause();
      if (url) URL.revokeObjectURL(url);
      url = "";
      setState("idle");
    };
    stop.current = stopCurrent = end;
    setState("loading");
    try {
      const wav = await speech(text);
      if (cancelled) return;
      url = URL.createObjectURL(wav);
      audio = new Audio(url);
      audio.onended = end;
      await audio.play();
      if (!cancelled) setState("playing");
    } catch (e) {
      if (cancelled) return;
      end();
      notify(e instanceof Error ? e.message : "Voice failed.");
    }
  }

  const busy = state !== "idle";
  return (
    <button type="button" onClick={busy ? () => stop.current?.() : play}
      className="inline-flex h-7 items-center gap-1.5 self-start rounded-full border border-line-strong bg-surface px-3 text-xs font-bold text-sub hover:bg-fill">
      {busy ? <EqBars on={state === "playing"} /> : <Volume2 aria-hidden className="size-3.5" />}
      {state === "loading" ? "Preparing…" : state === "playing" ? "Stop" : label}
    </button>
  );
}
