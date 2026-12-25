"use client";

import { useEffect, useState } from "react";
import { read } from "@/lib/api";
import { cn } from "@/lib/cn";
import { noteDraft } from "@/components/buddy/typed-text";

/**
 * What Buddy is doing while a reply is on its way: the chat agent's own status line ("Reading your plan…"), asked about
 * every 700 ms and shown as plain text. No spinner, no clock, no "taking too long": the line changes as the work does.
 * The lines are fixed text in chat_agent/progress.py, a few wordings each that rotate on a long step
 * (docs/CHAT_PROGRESS.md); the line's emphasis pulses between 0.4 and full opacity (.thinking-pulse).
 */
export function ThinkingLine({ className }: { className?: string }) {
  // shown until the agent's first line arrives, and kept if the progress endpoint is unreachable, so the wait is never blank
  const [line, setLine] = useState("Thinking…");
  // the reply so far, while the model writes it: shown in place of the line, so the answer starts appearing at once
  const [draft, setDraft] = useState("");

  useEffect(() => {
    let live = true;
    noteDraft(false); // a new turn: nothing of it has been shown yet
    const ask = () => read<{ active: boolean; latest: string | null; draft?: string }>("/api/chat/progress")
      .then((p) => {
        if (!live) return;
        if (p.latest) setLine(p.latest.replace(/\.\.\.$/, "…"));
        setDraft(p.draft ?? "");
        if (p.draft) noteDraft();
      })
      .catch(() => {});
    ask();
    const id = setInterval(ask, 700);
    return () => { live = false; clearInterval(id); };
  }, []);

  if (draft) {
    return <p aria-live="polite" className={cn("text-base leading-normal whitespace-pre-line text-[#222]", className)}>{draft}</p>;
  }
  return (
    <p role="status" aria-live="polite" className={cn("thinking-pulse text-sm text-muted", className)}>
      {line && <span key={line} className="word-in font-semibold">{line}</span>}
    </p>
  );
}
