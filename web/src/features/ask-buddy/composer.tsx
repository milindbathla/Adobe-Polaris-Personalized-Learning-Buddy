import { Paperclip, Square, X } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { useRef, useState } from "react";
import { MicButton } from "@/components/voice/mic-button";
import { cn } from "@/lib/cn";
import { ASSISTANT_NAME } from "@/lib/constants";
import { filesAllowed } from "@/lib/privacy";
import { acceptFile } from "./attachment";
import { COMMANDS, DEFAULT_PLACEHOLDER, type Mode, MODES } from "./content";

/** The ask box: one line, optional mode, optional PDF or text file. Enter sends. */
export function Composer({ draft, onDraft, mode, onMode, file, onFile, hasMessages, busy, reading, ready, onSubmit, onStop }: {
  draft: string;
  onDraft: (v: string) => void;
  mode: Mode | null;
  onMode: (m: Mode | null) => void;
  file: File | null;
  onFile: (f: File | null) => void;
  hasMessages: boolean;
  busy: boolean;
  reading: boolean;
  /** False until the student is known. */
  ready: boolean;
  onSubmit: () => void;
  onStop: () => void;
}) {
  const picker = useRef<HTMLInputElement>(null);
  const [pick, setPick] = useState(0);
  // "/" and then the start of a name lists the commands above the box; once there is a space, the usage line stays
  const typing = draft.startsWith("/") && !draft.includes(" ") ? draft.slice(1).toLowerCase() : null;
  const matches = typing === null || COMMANDS.some((c) => c.name === typing) ? [] : COMMANDS.filter((c) => c.name.startsWith(typing));  // a whole name typed sends on Enter
  const usage = draft.startsWith("/") && draft.includes(" ") ? COMMANDS.find((c) => c.name === draft.slice(1).split(" ")[0].toLowerCase()) : undefined;
  const choose = (name: string) => { onDraft(`/${name} `); setPick(0); };
  const canSend = ready && !busy && !reading && (draft.trim() !== "" || file !== null);
  return (
    <form onSubmit={(e) => { e.preventDefault(); if (canSend) onSubmit(); }}
      className="relative flex w-full max-w-[820px] flex-col gap-3 rounded-3xl border border-[#e6e6e6] bg-white/95 py-4 pr-4 pl-5 shadow-[0_16px_40px_rgba(120,60,40,0.10)] focus-within:border-[#c9d6ff] focus-within:shadow-[0_0_0_3px_rgba(59,99,251,0.12),0_16px_40px_rgba(120,60,40,0.10)]">
      {matches.length > 0 && (
        <ul role="listbox" aria-label="Commands" className="absolute bottom-full left-0 mb-2 w-full overflow-hidden rounded-2xl border border-[#e6e6e6] bg-white shadow-[0_16px_40px_rgba(120,60,40,0.12)]">
          {matches.map((c, i) => (
            <li key={c.name} role="option" aria-selected={i === pick % matches.length}>
              <button type="button" onMouseDown={(e) => { e.preventDefault(); choose(c.name); }}
                className={cn("flex w-full items-baseline gap-3 px-4 py-2 text-left text-sm", i === pick % matches.length ? "bg-fill" : "hover:bg-fill")}>
                <b className="shrink-0 text-ink">/{c.name}</b><span className="truncate text-sub">{c.hint}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {usage && <p className="-mb-1 text-xs text-sub">{usage.usage}</p>}
      <label className="flex items-center gap-2.5 py-1 text-sub">
        <BuddyMark aria-hidden className="size-[18px] shrink-0" />
        <input value={draft} onChange={(e) => { onDraft(e.target.value); setPick(0); }}
          onKeyDown={(e) => {
            if (!matches.length) return;
            if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); setPick((pick + (e.key === "ArrowDown" ? 1 : matches.length - 1)) % matches.length); }
            else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); choose(matches[pick % matches.length].name); }
            else if (e.key === "Escape") { e.stopPropagation(); onDraft(""); }
          }} maxLength={4000} autoComplete="off" aria-label={`Ask ${ASSISTANT_NAME}`}
          placeholder={hasMessages ? "Ask a follow-up" : (mode?.placeholder ?? DEFAULT_PLACEHOLDER)}
          className="min-w-0 flex-1 bg-transparent text-lg text-ink outline-none" />
      </label>
      <div className="flex flex-wrap items-center gap-2.5">
        <div role="group" aria-label="Mode" className="flex gap-2">
          {MODES.map((m) => (
            <button key={m.label} type="button" aria-pressed={m === mode} onClick={() => onMode(m === mode ? null : m)}
              className={cn("h-9 rounded-full border px-3.5 text-sm font-semibold whitespace-nowrap",
                m === mode ? "border-[#c9d6ff] bg-[#e9eeff] text-[#2c4bd9]" : "border-transparent bg-fill text-sub hover:bg-hover")}>
              {m.label}
            </button>
          ))}
        </div>
        <input ref={picker} type="file" accept="application/pdf,.pdf,.txt,.md,.csv,text/plain" className="sr-only" tabIndex={-1} aria-hidden
          onChange={(e) => { const f = acceptFile(e.target.files?.[0]); if (f) onFile(f); e.target.value = ""; }} />
        {file ? (
          <span className="flex h-9 max-w-[260px] items-center gap-1.5 rounded-full bg-fill pr-1 pl-3 text-sm text-sub"
            title="PDF pages are read by an OCR model through OpenRouter; the file leaves this machine for that.">
            <Paperclip aria-hidden className="size-4 shrink-0" />
            <span className="truncate">{file.name}</span>
            <button type="button" data-no-motion aria-label={`Remove ${file.name}`} disabled={reading} onClick={() => onFile(null)}
              className="grid size-7 shrink-0 place-items-center rounded-full hover:bg-hover"><X aria-hidden className="size-3.5" /></button>
          </span>
        ) : (
          <button type="button" onClick={() => filesAllowed() && picker.current?.click()} aria-label="Attach file" title="Attach a PDF or text file"
            className="grid size-9 shrink-0 place-items-center rounded-full bg-fill text-sub hover:bg-[#ebebeb] hover:text-ink">
            <Paperclip aria-hidden className="size-5" />
          </button>
        )}
        <MicButton onText={(text) => onDraft(`${draft} ${text}`.trim().slice(0, 4000))} />
        <button type={busy ? "button" : "submit"} onClick={busy ? (e) => { if (e.detail < 2) onStop(); } : undefined} disabled={!busy && !canSend} className={cn("ml-auto flex h-9 shrink-0 items-center gap-1.5 rounded-full bg-ink pr-4 pl-3 text-[15px] font-semibold text-white hover:bg-[#3a3d42] disabled:pointer-events-none disabled:opacity-45")}>
          {busy ? <Square aria-hidden className="pop size-3.5 fill-current" /> : <BuddyMark aria-hidden className={cn("size-5", reading && "animate-pulse")} />}
          {reading ? "Reading file…" : busy ? "Stop" : "Ask"}
        </button>
      </div>
    </form>
  );
}
