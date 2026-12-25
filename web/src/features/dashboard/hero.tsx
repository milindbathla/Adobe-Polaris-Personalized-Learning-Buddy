"use client";

import { uploadPdfAndWait } from "@/lib/pdf-jobs";
import { Paperclip, X } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { useEffect, useRef, useState } from "react";
import { buddyReplying } from "@/features/ask-buddy/ask-buddy";
import { FlowBlobs } from "@/components/ui/flow-blobs";
import { MicButton } from "@/components/voice/mic-button";
import { notify, toast } from "@/components/ui/toast";
import { ApiError } from "@/lib/api";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import { askBuddy, type Attachment, type BuddyScreen, SHORT_GOAL_KEY } from "@/lib/buddy";
import { ASSISTANT_NAME } from "@/lib/constants";
import { filesAllowed } from "@/lib/privacy";
import type { User } from "@/types/core";
import { useDashboardEmpty } from "./empty";
import { RecentWins } from "./recent-wins";

const ASK: { label: string; placeholder: string; prefix: string; screen: BuddyScreen } = {
  label: "Ask", placeholder: "What would you like to work on today?", prefix: "", screen: "CHAT",
};

const fade = (stops: string) => ({ maskImage: `linear-gradient(180deg, ${stops})` });

const BACKDROP = {
  ...fade("#000 calc(100% - 32px), transparent 100%"),
  background:
    "linear-gradient(180deg,rgb(var(--fade-rgb) / 0) 0%,rgb(var(--fade-rgb) / 0.35) 34%,rgb(var(--fade-rgb) / 0.86) 62%,rgb(var(--fade-rgb)) 86%),radial-gradient(70% 120% at 0% 0%,#EE7F9E 0%,rgba(238,127,158,0) 62%),radial-gradient(60% 120% at 100% 0%,#EE9C4E 0%,rgba(238,156,78,0) 64%),linear-gradient(90deg,#F2A6BB 0%,#F4C9C4 38%,#F4D2B2 62%,#F0B077 100%)",
};

const MAX_BYTES = 15 * 1024 * 1024;
const TEXT_FILE = /\.(txt|md|csv)$/i;

/** CHAT-003: a PDF is stored and read into a note first (OCR, else text layer), so Buddy reads the note's text;
 *  a plain-text file is read here. Either way the text goes with the question as an uploaded block. */
async function attach(file: File): Promise<Attachment> {
  if (TEXT_FILE.test(file.name)) return { name: file.name, text: await file.text() };
  const r = await uploadPdfAndWait(file);
  return { name: file.name, noteId: r.note_id };
}

// The small hours are still the evening before, not "morning".
const greeting = (hour: number) => (hour >= 5 && hour < 12 ? "Good morning" : hour >= 12 && hour < 17 ? "Good afternoon" : "Good evening");

export function Hero() {
  const { data: user } = useApi<User>("/api/me");
  const mode = ASK;
  const [file, setFile] = useState<File | null>(null);
  const [reading, setReading] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const prompt = useRef<HTMLInputElement>(null);
  const { fresh } = useDashboardEmpty();
  const [docked, setDocked] = useState(false);
  const mark = useRef<HTMLSpanElement>(null);
  const dock = useRef<HTMLElement>(null);

  // A short-term goal from the Add-a-goal screen: the chat asks for what is missing and saves it.
  useEffect(() => {
    const goal = sessionStorage.getItem(SHORT_GOAL_KEY);
    if (!goal) return;
    // after the chat has started listening
    const timer = window.setTimeout(() => {
      sessionStorage.removeItem(SHORT_GOAL_KEY);
      askBuddy({ text: `Add a short-term goal: ${goal}`, screen: "PLAN" });
    }, 400);
    return () => window.clearTimeout(timer);
  }, []);

  // Once the box reaches the top bar it becomes a one-line slab and stays there for the rest of the page.
  useEffect(() => {
    const io = new IntersectionObserver(([e]) => {
      const next = !e.isIntersecting && e.boundingClientRect.top < 80;
      // Its place keeps the full height, so nothing below jumps when the box shrinks.
      if (dock.current) dock.current.style.minHeight = next ? `${dock.current.offsetHeight}px` : "";
      setDocked(next);
    }, { rootMargin: "-64px 0px 0px 0px" });
    io.observe(mark.current!);
    return () => io.disconnect();
  }, []);

  function pick(f: File | undefined) {
    if (!f || !filesAllowed()) return;
    if (!/\.pdf$/i.test(f.name) && !TEXT_FILE.test(f.name)) return notify("Attach a PDF or a text file (.txt, .md, .csv).");
    if (f.size > MAX_BYTES) return toast.error("The file is larger than 15 MB.");
    setFile(f);
  }

  return (
    <>
      <div className="relative -mx-8 -mt-7 px-8 pt-5">
        <div aria-hidden className="absolute inset-x-0 top-0 h-[272px] overflow-hidden">
          <div data-banner-glow className="absolute inset-0" style={BACKDROP} />
          <FlowBlobs />
          <div
            className="absolute inset-0"
            style={{
              ...fade("#000 0%, rgba(0,0,0,0.6) 45%, transparent 85%"),
              backgroundImage: "radial-gradient(rgba(120,60,50,0.13) 1px, transparent 1.2px)",
              backgroundSize: "10px 10px",
            }}
          />
          <div
            className="absolute inset-x-0 bottom-0 h-8 backdrop-blur-[6px]"
            style={{
              ...fade("#000 0%, rgba(0,0,0,0.75) 40%, transparent 100%"),
              background: "linear-gradient(180deg,rgb(var(--fade-rgb) / 0.9) 0%,rgb(var(--fade-rgb) / 0.55) 50%,rgb(var(--fade-rgb) / 0) 100%)",
            }}
          />
        </div>
        <div className="rise relative">
          <h1 className="text-center text-[36px] leading-[1.05] font-black tracking-[-0.025em] text-balance text-ink">
            {user ? `${greeting(new Date().getHours())}, ${user.firstName}` : "Hello"}
          </h1>
        </div>
        <span ref={mark} aria-hidden className="absolute bottom-0 left-0 h-px w-px" />
      </div>

      {/* A direct child of the page column, so it can stay stuck however far the page scrolls. */}
      <section ref={dock} aria-label={`Ask ${ASSISTANT_NAME}`} className="pointer-events-none sticky top-16 z-30 -mx-8 -mt-[18px] flex items-start justify-center px-8 pt-2">
        <div aria-hidden className={cn("absolute inset-x-0 top-0 h-[68px] border-b border-hover bg-page/90 backdrop-blur-md transition-opacity", docked ? "opacity-100" : "opacity-0")} />
        <form onSubmit={async (e) => {
          e.preventDefault();
          if (reading) return;
          // Checked before any upload: a refused question keeps its text and file, and the box says why.
          if (buddyReplying() && (file || (e.currentTarget.elements.namedItem("prompt") as HTMLInputElement).value.trim())) return askBuddy({ text: "wait" });
          const input = e.currentTarget.elements.namedItem("prompt") as HTMLInputElement;
          const typed = input.value.trim() || (file ? "Summarise the attached file" : "");
          let attachment: Attachment | undefined;
          if (file) {
            setReading(true);
            try {
              attachment = await attach(file);
            } catch (err) {
              setReading(false);
              return notify(err instanceof ApiError && err.detail ? err.detail : "The file couldn’t be read.");
            }
            setReading(false);
          }
          askBuddy({ text: typed ? `${mode.prefix}${typed}` : undefined, screen: mode.screen, attachment });
          input.value = "";
          setFile(null);
        }}
          className={cn("pointer-events-auto relative flex w-full max-w-[820px] border backdrop-blur-md has-[input[name=prompt]:focus-visible]:outline-2 has-[input[name=prompt]:focus-visible]:outline-offset-2 has-[input[name=prompt]:focus-visible]:outline-[#3b63fb]",
            docked ? "h-[52px] items-center gap-2.5 rounded-full border-line-strong bg-white pr-2 pl-4 shadow-[0_6px_18px_rgba(0,0,0,0.08)] motion-safe:animate-[rise-in_0.25s_var(--ease)]"
              : "min-h-[112px] flex-col gap-2.5 rounded-3xl border-white/90 bg-white/90 p-4 shadow-[0_16px_40px_rgba(120,60,40,0.10)]")}>
          <label className={cn("flex items-center gap-2.5 rounded-lg py-1 text-sub", docked && "min-w-0 flex-1")}>
            <BuddyMark aria-hidden className="size-4 shrink-0" />
            <input ref={prompt} name="prompt" autoComplete="off" aria-label={`Ask ${ASSISTANT_NAME}`} placeholder={mode.placeholder}
              className="min-w-0 flex-1 bg-transparent text-lg text-ink outline-none focus-visible:outline-none!" />
          </label>
          <div className={cn("flex items-center gap-2.5", docked ? "shrink-0" : "mt-auto flex-wrap")}>
            <input ref={picker} type="file" accept="application/pdf,.pdf,.txt,.md,.csv,text/plain" className="sr-only" tabIndex={-1} aria-hidden
              onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ""; }} />
            {file ? (
              <span className="flex h-9 max-w-[260px] items-center gap-1.5 rounded-full bg-fill pr-1 pl-3 text-sm text-sub"
                title="PDF pages are read by an OCR model through OpenRouter; the file leaves this machine for that.">
                <Paperclip aria-hidden className="size-4 shrink-0" />
                <span className="truncate">{file.name}</span>
                <button type="button" aria-label={`Remove ${file.name}`} disabled={reading} onClick={() => setFile(null)}
                  className="grid size-7 shrink-0 place-items-center rounded-full hover:bg-hover"><X aria-hidden className="size-3.5" /></button>
              </span>
            ) : (
              <button type="button" onClick={() => filesAllowed() && picker.current?.click()} aria-label="Attach file" title="Attach a PDF or text file"
                className="grid size-9 shrink-0 place-items-center rounded-full bg-fill text-sub hover:bg-hover">
                <Paperclip aria-hidden className="size-[18px]" />
              </button>
            )}
            <MicButton onText={(text) => { if (prompt.current) prompt.current.value = `${prompt.current.value} ${text}`.trim().slice(0, 4000); }} />
            {/* Enter sends; a separate Ask button was redundant (to-do board). */}
            {reading && <span role="status" className="ml-auto flex items-center gap-2 text-sm text-sub"><BuddyMark aria-hidden className="size-4 animate-pulse" />Reading file…</span>}
          </div>
        </form>
      </section>

      {/* A new student has no wins to show, so nothing sits under the box. */}
      {fresh ? <div className="pb-5" /> : <div className="relative -mt-2.5 flex justify-center pb-5"><RecentWins /></div>}
    </>
  );
}
