"use client";

import { ArrowLeft, History, Plus, X } from "lucide-react";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { markFresh } from "@/components/buddy/typed-text";
import { trap } from "@/components/ui/drawer";
import { FlowBlobs } from "@/components/ui/flow-blobs";
import { notify } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { applyFocusTimerActions, getStudyTimerContext } from "@/features/study-timer/store";
import { type Attachment, BUDDY_EVENT, type BuddyAsk, type BuddyScope, type BuddyScreen } from "@/lib/buddy";
import { cn } from "@/lib/cn";
import { ASSISTANT_NAME } from "@/lib/constants";
import type { User } from "@/types/core";
import { attach } from "./attachment";
import { Composer } from "./composer";
import { type Mode, MODES } from "./content";
import { EmptyState } from "./empty-state";
import { HistoryPanel } from "./history-panel";
import { type Failure, MessageList } from "./messages";
import { addChat, appendMessage, dropMessage, getChats, mergeServerTurns, patchMessage, type SavedTurn, useChats } from "./store";
import type { Chat, ChatCard, ChatReply, Message } from "./types";

const newId = (p: string) => `${p}_${crypto.randomUUID().replace(/-/g, "").slice(0, 16)}`;

/** Same soft pink-to-orange wash as the dashboard's Ask box, fading into the page. */
const BACKDROP = {
  background:
    "linear-gradient(180deg,rgb(var(--fade-rgb) / 0) 0%,rgb(var(--fade-rgb) / 0.55) 45%,rgb(var(--fade-rgb) / 0.9) 75%,rgb(var(--fade-rgb)) 100%),radial-gradient(70% 120% at 0% 0%,#EE7F9E 0%,rgba(238,127,158,0) 62%),radial-gradient(60% 120% at 100% 0%,#EE9C4E 0%,rgba(238,156,78,0) 64%),linear-gradient(90deg,#F2A6BB 0%,#F4C9C4 38%,#F4D2B2 62%,#F0B077 100%)",
};
const DOTS = {
  backgroundImage: "radial-gradient(rgba(120,60,50,0.13) 1px, transparent 1.2px)",
  backgroundSize: "10px 10px",
  maskImage: "linear-gradient(180deg,#000 0%,rgba(0,0,0,0.6) 45%,transparent 85%)",
};

const HEADER_BTN = "grid size-10 shrink-0 place-items-center rounded-full border";

const fromReply = (r: ChatReply): Message => ({
  id: newId("r"),
  role: "buddy",
  text: r.text,
  returnLine: r.returnLine,
  sources: Array.from(new Set(r.citations.map((c) => c.source))),
  cards: r.cards.map(({ cardId, title, lines, label, options }) => ({ cardId, title, lines, label, options })),
});

/** A reply that just arrived: marked so only it types out (messages already on screen or in history do not). */
function freshReply(r: ChatReply): Message {
  const m = fromReply(r);
  markFresh(m.id);
  return m;
}

/** The open chat is remembered for this tab, so a reload stays on it. */
const ACTIVE_KEY = "ask:active-chat";
const activeListeners = new Set<() => void>();
function readActive() {
  try { return sessionStorage.getItem(ACTIVE_KEY); } catch { return null; }
}
function setActiveId(id: string | null) {
  try {
    if (id) sessionStorage.setItem(ACTIVE_KEY, id);
    else sessionStorage.removeItem(ACTIVE_KEY);
  } catch { /* not remembered */ }
  activeListeners.forEach((l) => l());
}
const subscribeActive = (l: () => void) => { activeListeners.add(l); return () => { activeListeners.delete(l); }; };

/** Chats with a request in flight from this page load (empty after a reload). */
const waiting = new Set<string>();
/** True while a reply is awaited: a new question is not taken then, so Ask boxes keep their text. */
export const buddyReplying = () => waiting.size > 0;

/** What the question that opened the chat was about; follow-ups in that chat keep it. */
interface Context { screen?: BuddyScreen; selectedRef?: string; scope?: BuddyScope }

function newChat(question: string): Chat {
  return {
    id: newId("c"), sessionId: newId("s_web"), pinned: false, archived: false, updatedAt: Date.now(), messages: [],
    title: question.length > 38 ? `${question.slice(0, 38)}...` : question,
  };
}

const isAbort = (e: unknown) => e instanceof DOMException && e.name === "AbortError";

function failureText(e: unknown, fallback: string) {
  const slow = e instanceof ApiError && (e.status === 504 || /too long/i.test(e.detail));
  if (slow) return `${ASSISTANT_NAME} is slow right now (the model provider is busy). Your message was kept; try again.`;
  return e instanceof ApiError && e.detail ? e.detail : fallback;
}

/** The Ask Polaris chat, a modal over any page: one conversation at a time, earlier ones in the history panel.
 *  Mounted once by the layout; every Ask box opens it through askBuddy() (lib/buddy). Closed, it draws nothing but
 *  keeps its draft and any reply on the way. Questions go to the orchestrator (/api/chat/turn); the transcripts are
 *  saved in this browser. */
export function AskBuddy() {
  const { data: user } = useApi<User>("/api/me");
  const chats = useChats(user?.studentId);
  const activeId = useSyncExternalStore(subscribeActive, readActive, () => null);
  const [draft, setDraft] = useState("");
  const [mode, setMode] = useState<Mode | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [reading, setReading] = useState(false);
  const [pending, setPending] = useState<string[]>([]);
  const [applying, setApplying] = useState<string | null>(null);
  const aborts = useRef<Record<string, AbortController | undefined>>({});
  const [failures, setFailures] = useState<Record<string, Failure | undefined>>({});
  const [historyOpen, setHistoryOpen] = useState(false);
  const historyButton = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const context = useRef<Context>({});
  /** A question that arrived before the student was known. */
  const [held, setHeld] = useState<BuddyAsk | null>(null);
  const dialog = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement | null>(null);

  // The server's saved turns (other browsers, replies that came late), read each time the chat is opened.
  const loaded = open && chats !== null;
  useEffect(() => {
    if (loaded) api<{ turns: SavedTurn[] }>("/api/chat/history?limit=200").then((r) => mergeServerTurns(r.turns)).catch(() => undefined);
  }, [loaded]);

  const active = chats?.find((c) => c.id === activeId) ?? null;
  const busy = active ? pending.includes(active.id) : false;

  const setFailure = (chatId: string, f: Failure | undefined) => setFailures((all) => ({ ...all, [chatId]: f }));
  const setBusy = (chatId: string, on: boolean) => setPending((p) => (on ? [...p, chatId] : p.filter((id) => id !== chatId)));

  async function send(text: string, opts: { screen?: BuddyScreen; file?: File | null; attachment?: Attachment; chatId?: string } = {}) {
    const clean = text.trim();
    if (!user || !clean || busy || reading) return; // before the profile loads there is nowhere to keep the chat
    const about = context.current;
    const screen = opts.screen ?? about.screen ?? "CHAT";

    let attachment = opts.attachment;
    if (opts.file) {
      setReading(true);
      try {
        attachment = await attach(opts.file);
      } catch (err) {
        setReading(false);
        return notify(err instanceof ApiError && err.detail ? err.detail : "The file couldn’t be read.");
      }
      setReading(false);
    }

    // The chat is created with its first question, as in the design.
    let chat: Chat | undefined = getChats().find((c) => c.id === (opts.chatId ?? active?.id));
    if (!chat) {
      chat = newChat(clean);
      addChat(chat);
      setActiveId(chat.id);
    }
    const chatId = chat.id;
    const clientMessageId = newId("m");
    appendMessage(chatId, { id: clientMessageId, role: "user", text: clean, file: attachment && { name: attachment.name, noteId: attachment.noteId } });
    setDraft("");
    setFile(null);
    setMode(null); // a mode applies to one question, so an answer to the reply is not prefixed again
    setFailure(chatId, undefined);
    setBusy(chatId, true);
    waiting.add(chatId);
    const ctl = new AbortController();
    aborts.current[chatId] = ctl;
    try {
      const reply = await api<ChatReply>("/api/chat/turn", {
        method: "POST", signal: ctl.signal,
        body: JSON.stringify({ text: clean, sessionId: chat.sessionId, clientMessageId, screen, selectedRef: about.selectedRef, scope: about.scope, attachment,
          focusTimer: getStudyTimerContext() }),
      });
      applyFocusTimerActions(reply.clientActions);
      appendMessage(chatId, freshReply(reply));
      // A typed request can change the calendar or plan with no card to press.
      window.dispatchEvent(new CustomEvent("buddy:changed"));
    } catch (e) {
      setFailure(chatId, {
        text: isAbort(e) ? "Stopped waiting. If Polaris had already changed something, it will show on your calendar."
          : failureText(e, `${ASSISTANT_NAME} couldn't answer just now.`),
        retry: () => {
          dropMessage(chatId, clientMessageId);
          setFailure(chatId, undefined);
          void send(clean, { screen, attachment, chatId });
        },
      });
    } finally {
      waiting.delete(chatId);
      setBusy(chatId, false);
    }
  }

  async function choose(messageId: string, card: ChatCard, option: { id: string; label: string }) {
    if (!active || busy) return;
    const { id: chatId, sessionId } = active;
    patchMessage(chatId, messageId, { answered: option.label });
    setFailure(chatId, undefined);
    setBusy(chatId, true);
    setApplying(messageId);
    const ctl = new AbortController();
    aborts.current[chatId] = ctl;
    try {
      const reply = await api<ChatReply>(`/api/chat/cards/${encodeURIComponent(card.cardId)}`, {
        method: "POST", signal: ctl.signal, body: JSON.stringify({ optionId: option.id, sessionId }),
      });
      appendMessage(chatId, freshReply(reply));
      // An applied choice may have changed the plan or calendar: let open screens refetch.
      window.dispatchEvent(new CustomEvent("buddy:changed"));
    } catch (e) {
      patchMessage(chatId, messageId, { answered: undefined });
      setFailure(chatId, { text: isAbort(e) ? "Stopped waiting. If the change went through, it will show on your calendar." : failureText(e, "That choice didn't go through.") });
    } finally {
      setBusy(chatId, false);
      setApplying(null);
    }
  }

  /** Stops the waiting only; the server may still finish, and its reply shows up when the chat is opened again. */
  function stop() {
    if (active) aborts.current[active.id]?.abort();
  }

  function startNewChat() {
    context.current = {};
    setActiveId(null);
    setDraft("");
    setMode(null);
    setFile(null);
  }

  function closeHistory() {
    setHistoryOpen(false);
    historyButton.current?.focus();
  }

  function close() {
    setOpen(false);
    setHistoryOpen(false);
    opener.current?.focus();
  }

  const sendRef = useRef(send);
  useEffect(() => { sendRef.current = send; });

  useEffect(() => {
    const onAsk = (e: Event) => {
      const ask = (e as CustomEvent<BuddyAsk>).detail ?? {};
      if (!dialog.current) opener.current = document.activeElement as HTMLElement | null;
      setOpen(true);
      if (!ask.text) return;
      if (buddyReplying()) return notify(`${ASSISTANT_NAME} is still replying. Send your next question when the reply arrives.`);
      context.current = { screen: ask.screen, selectedRef: ask.selectedRef, scope: ask.scope };
      setHeld(ask);
    };
    window.addEventListener(BUDDY_EVENT, onAsk);
    return () => window.removeEventListener(BUDDY_EVENT, onAsk);
  }, []);

  useEffect(() => {
    if (!held?.text || !user) return;
    const { text, attachment } = held;
    const t = window.setTimeout(() => { setHeld(null); void sendRef.current(text, { attachment }); });
    return () => window.clearTimeout(t);
  }, [held, user]);

  // Moving to another page (a link inside the chat, browser Back) puts the chat away.
  const pathname = usePathname();
  const [at, setAt] = useState(pathname);
  if (at !== pathname) {
    setAt(pathname);
    setOpen(false);
    setHistoryOpen(false);
  }

  useEffect(() => {
    if (open && !dialog.current?.contains(document.activeElement)) dialog.current?.focus();
  }, [open]);

  if (!open) return null;
  const messages = active?.messages ?? [];
  const last = messages[messages.length - 1];
  // A question left without a reply (the page was reloaded while Buddy was answering).
  const unanswered: Failure | null = active && last?.role === "user" && !busy && !waiting.has(active.id)
    ? {
      text: "No reply arrived for this question. If Polaris had already changed something, it will show on your calendar.",
      retry: () => { dropMessage(active.id, last.id); void send(last.text, { chatId: active.id }); },
    }
    : null;
  return createPortal(
    <div className="fixed inset-0 z-50 grid grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)] place-items-center sm:p-4">
      <div aria-hidden onClick={close} className="absolute inset-0 bg-black/30" />
      <div ref={dialog} role="dialog" aria-modal="true" aria-label={`Ask ${ASSISTANT_NAME}`} tabIndex={-1}
        onKeyDown={(e) => {
          trap(e);
          if (e.key !== "Escape") return;
          e.stopPropagation(); // a drawer underneath stays open
          close();
        }}
        className="fade-in relative flex h-full w-full flex-col overflow-clip bg-page shadow-[0_24px_64px_rgba(0,0,0,0.22)] outline-none sm:h-[min(820px,100%)] sm:max-w-[960px] sm:rounded-3xl">
      <div aria-hidden data-banner-glow className="pointer-events-none absolute inset-x-0 top-0 h-[230px] opacity-40" style={BACKDROP} />
      <FlowBlobs className="h-[230px] bottom-auto opacity-40" />
      <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[230px]" style={DOTS} />

      <div className="rise relative z-[2] flex shrink-0 items-center gap-3 pt-5 pr-4 pb-2 pl-4 sm:pr-6 sm:pl-8">
        <div className="mr-auto flex min-w-0 flex-col gap-0.5">
          <h1 className="text-[22px] leading-[1.1] font-black tracking-[-0.02em] whitespace-nowrap text-ink sm:text-[28px]">Ask {ASSISTANT_NAME}</h1>
          <p className="truncate text-sm text-sub">{active?.title ?? "New chat"}</p>
        </div>
        <button type="button" onClick={startNewChat} aria-label="New chat" title="New chat" className={cn(HEADER_BTN, "border-line-strong bg-surface text-text hover:border-disabled hover:bg-fill")}>
          <Plus aria-hidden className="size-[18px]" />
        </button>
        <button ref={historyButton} type="button" aria-label={historyOpen ? "Back to chat" : "Chat history"} title={historyOpen ? "Back to chat" : "Chat history"} aria-expanded={historyOpen} aria-controls="ask-history" onClick={() => setHistoryOpen(!historyOpen)}
          className={cn(HEADER_BTN, historyOpen ? "border-[#c9d6ff] bg-[#e9eeff] text-[#2c4bd9]" : "border-line-strong bg-surface text-text hover:border-disabled hover:bg-fill")}>
          {historyOpen ? <ArrowLeft aria-hidden className="size-[18px]" /> : <History aria-hidden className="size-[18px]" />}
        </button>
        <button type="button" onClick={close} aria-label="Close" className="grid size-10 shrink-0 place-items-center rounded-full bg-surface text-text hover:bg-fill">
          <X aria-hidden className="size-[18px]" />
        </button>
      </div>

      {/* column-reverse keeps the newest message in view without any scrolling code. */}
      <div role="log" aria-label="Conversation" className={cn("relative z-[1] flex min-h-0 flex-1 overflow-y-auto px-4 [scrollbar-color:#d6d6d6_transparent] [scrollbar-width:thin] sm:px-8", messages.length === 0 && !busy ? "flex-col" : "flex-col-reverse")}>
        <div className="rise mx-auto flex w-full max-w-[820px] flex-col gap-[22px] pt-4 pb-6">
          {messages.length === 0 && !busy ? (
            <EmptyState name={user?.firstName} onPick={(s) => void send(s.ask, { screen: MODES.find((x) => x.label === s.mode)?.screen })} />
          ) : (
            <MessageList messages={messages} typing={busy} failure={active ? (failures[active.id] ?? unanswered) : null} busy={busy} applying={applying} onStop={stop}
              onSend={(t) => void send(t, { screen: mode?.screen })} onChoose={choose}
              onFeedback={(id, feedback) => active && patchMessage(active.id, id, { feedback })} />
          )}
        </div>
      </div>

      <div className="relative z-[2] flex shrink-0 flex-col items-center gap-2.5 px-4 pb-4 sm:px-8">
        <Composer draft={draft} onDraft={setDraft} mode={mode} onMode={setMode} file={file} onFile={setFile}
          hasMessages={messages.length > 0} busy={busy} reading={reading} ready={!!user} onStop={stop}
          onSubmit={() => void send(draft.trim() ? `${draft.startsWith("/") ? "" : mode?.prefix ?? ""}${draft.trim()}` : "Summarise the attached file", { screen: mode?.screen, file })} />
        <p className="text-center text-xs text-muted">{ASSISTANT_NAME} can make mistakes. Check dates and deadlines in Timeline.</p>
      </div>

      <HistoryPanel open={historyOpen} chats={chats ?? []} activeId={active?.id ?? null} onClose={closeHistory}
        onOpenChat={(id) => { context.current = {}; setActiveId(id); setDraft(""); }}
        onNewChat={startNewChat}
        onRemoved={(id) => { if (readActive() === id) setActiveId(null); }} />
      </div>
    </div>,
    document.body,
  );
}
