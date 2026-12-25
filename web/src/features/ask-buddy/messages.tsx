import { Check, Copy, Paperclip, ThumbsDown, ThumbsUp } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import Link from "next/link";
import { ThinkingLine } from "@/components/buddy/thinking-line";
import { RevealTail, TypedText } from "@/components/buddy/typed-text";
import { notify } from "@/components/ui/toast";
import { cn } from "@/lib/cn";
import { BUDDY_ORB } from "./empty-state";
import type { ChatCard, Message } from "./types";

export interface Failure { text: string; retry?: () => void }

/** What a closed card read back from the server says in place of its buttons. */
const CLOSED = { applied: "Done", declined: "Not now", expired: "Expired", failed: "Failed", undone: "Undone" };

const ICON_BTN = "grid size-8 place-items-center rounded-lg text-muted hover:bg-[#ebebeb] hover:text-ink aria-pressed:text-ink";

/** Pages a reply may send the student to: the path in the text becomes a button under it (live and in the history,
 * which keeps only the text). chat_agent/actions.py names /goals/rate after a new goal is set. */
const APP_LINKS: { path: string; label: string }[] = [{ path: "/goals/rate", label: "Rate what you know →" }];

/** The reply without the paths of APP_LINKS ("on the rating screen, /goals/rate." -> "on the rating screen."), and
 * the buttons for them. */
export function appLinks(text: string) {
  const links = APP_LINKS.filter((l) => text.includes(l.path));
  const clean = links.reduce((t, l) => t.replace(new RegExp(`[,:]?\\s*\\(?${l.path.replace(/\//g, "\\/")}\\)?`, "g"), ""), text);
  return { text: clean, links };
}

function Orb({ className }: { className?: string }) {
  return (
    <span aria-hidden className={cn("grid shrink-0 place-items-center rounded-full text-ink", BUDDY_ORB, className)}>
      <BuddyMark className="size-4" />
    </span>
  );
}

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    notify("Answer copied.");
  } catch {
    notify("Couldn't copy. Select the text and copy it instead.");
  }
}

export function MessageList({ messages, typing, failure, busy, applying, onSend, onChoose, onFeedback }: {
  messages: Message[];
  typing: boolean;
  failure: Failure | null;
  busy: boolean;
  /** The message whose card choice is being applied right now. */
  applying: string | null;
  onStop: () => void;
  onSend: (text: string) => void;
  onChoose: (messageId: string, card: ChatCard, option: { id: string; label: string }) => void;
  onFeedback: (messageId: string, value: "up" | "down" | undefined) => void;
}) {
  return (
    <>
      {messages.map((m) => { const shown = appLinks(m.text ?? ""); return m.role === "user" ? <UserMessage key={m.id} m={m} /> : (
        <div key={m.id} className="flex items-start gap-3.5">
          <Orb className="size-8" />
          <div className="flex min-w-0 flex-1 flex-col gap-3 pt-[3px]">
            {m.text && <TypedText id={m.id} text={shown.text} className="text-base leading-normal whitespace-pre-line text-[#222]" />}
            <RevealTail id={m.id} text={shown.text} className="flex flex-col gap-3">
            {shown.links.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {shown.links.map((l) => (
                  <Link key={l.path} href={l.path} className="inline-flex h-9 items-center rounded-full bg-ink px-4 text-sm font-bold text-white hover:opacity-90">{l.label}</Link>
                ))}
              </div>
            )}
            {m.items && m.items.length > 0 && (
              <div className="flex flex-col rounded-2xl border border-[#e6e6e6] bg-surface px-4 py-0.5">
                {m.items.map((it, i) => (
                  <div key={it.k} className={cn("flex items-baseline gap-3 py-[11px]", i > 0 && "border-t border-[#efefef]")}>
                    <b className="w-[76px] shrink-0 text-sm font-bold text-[#2c4bd9]">{it.k}</b>
                    <span className="text-[15px] leading-[1.4] text-[#222]">{it.v}</span>
                  </div>
                ))}
              </div>
            )}
            {m.returnLine && <p className="text-[13px] text-muted">{m.returnLine}</p>}
            {m.sources && m.sources.length > 0 && <p className="text-xs text-muted">Based on: {m.sources.join(", ")}</p>}
            {m.cards?.map((card) => (
              <div key={card.cardId} className="rounded-2xl border border-line bg-surface p-4">
                {card.label && <p className="mb-1 text-[12px] font-bold text-muted">{card.label}</p>}
                <p className="text-sm font-bold text-ink">{card.title}</p>
                {card.lines.length > 0 && <ul className="mt-1 list-disc pl-4 text-[13px] text-sub">{card.lines.map((l) => <li key={l}>{l}</li>)}</ul>}
                <div className="mt-3 flex flex-wrap gap-2">
                  {card.status && card.status !== "proposed" && applying !== m.id ? <span className="text-[13px] font-bold text-sub">{CLOSED[card.status]}</span>
                    : m.answered ? (
                    <span className="flex items-center gap-2 text-[13px] font-bold text-sub">
                      {applying === m.id ? <span aria-hidden className="spark-ring" /> : <Check aria-hidden className="pop size-4 text-teal-ink" />}
                      You chose: {m.answered}
                    </span>)
                    : card.options.map((o, i) => (
                      <button key={o.id} type="button" disabled={busy} onClick={() => onChoose(m.id, card, o)}
                        className={cn("h-8 rounded-full px-3.5 text-[13px] font-bold disabled:opacity-40", i === 0 ? "bg-ink text-white" : "border border-line-strong bg-surface text-text hover:bg-fill")}>
                        {o.label}
                      </button>
                    ))}
                </div>
              </div>
            ))}
            {m.chips && m.chips.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {m.chips.map((c) => (
                  <button key={c} type="button" disabled={busy} onClick={() => onSend(c)}
                    className="h-9 rounded-full border border-transparent bg-fill px-3.5 text-sm font-semibold text-sub hover:bg-[#e6e6e6] disabled:opacity-40">{c}</button>
                ))}
              </div>
            )}
            </RevealTail>
            <div className="-ml-2 flex gap-0.5">
              <button type="button" data-no-motion aria-label="Copy answer" title="Copy" onClick={() => copy(m.text)} className={ICON_BTN}>
                <Copy aria-hidden className="size-4" />
              </button>
              <button type="button" data-no-motion aria-label="Good answer" title="Good answer" aria-pressed={m.feedback === "up"}
                onClick={() => onFeedback(m.id, m.feedback === "up" ? undefined : "up")} className={cn(ICON_BTN, m.feedback === "up" && "bg-fill")}>
                <ThumbsUp aria-hidden className="size-4" />
              </button>
              <button type="button" data-no-motion aria-label="Not helpful" title="Not helpful" aria-pressed={m.feedback === "down"}
                onClick={() => onFeedback(m.id, m.feedback === "down" ? undefined : "down")} className={cn(ICON_BTN, m.feedback === "down" && "bg-fill")}>
                <ThumbsDown aria-hidden className="size-4" />
              </button>
            </div>
          </div>
        </div>
      ); })}
      {typing && (
        <div className="flex items-center gap-3.5">
          <Orb className="size-8" />
          <ThinkingLine />
        </div>
      )}
      {failure && (
        <div role="alert" className="shake flex max-w-[90%] flex-wrap items-center gap-2 self-start rounded-2xl border border-red/40 bg-surface px-4 py-2.5 text-sm text-red">
          <span>{failure.text}</span>
          {failure.retry && (
            <button type="button" disabled={busy} onClick={failure.retry} className="h-7 rounded-full bg-ink px-3 text-xs font-bold text-white disabled:opacity-40">Try again</button>
          )}
        </div>
      )}
    </>
  );
}

function UserMessage({ m }: { m: Message }) {
  const chip = "flex items-center gap-1 rounded-full border border-line bg-surface px-2.5 py-0.5 text-xs text-sub hover:bg-fill";
  return (
    <div className="flex flex-col items-end gap-1">
      {m.file && (m.file.noteId
        ? <Link href="/workbook?tab=notes" title="The PDF was saved as a note in your Workbook" className={chip}>
            <Paperclip aria-hidden className="size-3" />{m.file.name} · saved to Notes</Link>
        : <span className={chip}><Paperclip aria-hidden className="size-3" />{m.file.name}</span>)}
      <p className="max-w-[78%] rounded-[20px] rounded-br-md bg-ink px-[18px] py-3 text-base leading-[1.45] break-words whitespace-pre-line text-white">{m.text}</p>
    </div>
  );
}
