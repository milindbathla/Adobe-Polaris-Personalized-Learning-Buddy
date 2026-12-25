"use client";

import { useSyncExternalStore } from "react";
import type { Chat, ChatCard, Message } from "./types";

/** Conversations live in this browser only (nothing here is sent to the server except the questions themselves). */
const LEGACY_KEY = "compass:ask-chats";
const keyFor = (studentId: string) => `${LEGACY_KEY}:${studentId}`;

/** Whose chats are loaded. Each student has their own copy, so a new student on the same browser never sees another's. */
let owner: string | null = null;
let current: Chat[] | null = null;

function bind(studentId: string) {
  if (owner === studentId) return;
  owner = studentId;
  current = null;
  try {
    localStorage.removeItem(LEGACY_KEY); // the old shared copy: it had no owner, so it is dropped
  } catch {
    // blocked storage: nothing to remove
  }
}
const listeners = new Set<() => void>();

function read(): Chat[] {
  try {
    const raw = localStorage.getItem(keyFor(owner!));
    if (raw !== null) {
      const saved: unknown = JSON.parse(raw);
      // ids like "c2" were the invented sample chats of earlier builds: they are dropped
      if (Array.isArray(saved)) return (saved as Chat[]).filter((c) => !/^c\d+$/.test(c.id));
    }
  } catch {
    // unreadable or blocked storage: start empty
  }
  return [];
}

function save(chats: Chat[]) {
  try {
    if (owner) localStorage.setItem(keyFor(owner), JSON.stringify(chats));
  } catch {
    // storage full or blocked: the chats still work for this visit
  }
}

export function getChats(): Chat[] {
  if (!owner) return [];
  current ??= read();
  return current;
}

function commit(next: Chat[]) {
  current = next;
  save(next);
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  const onStorage = (e: StorageEvent) => {
    if (!owner || e.key !== keyFor(owner)) return;
    current = read();
    listener();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

/** null until the student is known and the browser's copy is read, so the first render matches the server's. */
export function useChats(studentId: string | undefined): Chat[] | null {
  return useSyncExternalStore(subscribe, () => {
    if (!studentId) return null;
    bind(studentId);
    return getChats();
  }, () => null);
}

export interface SavedTurn { id: string; role: "student" | "buddy"; text: string; at: string | null; sessionId: string | null; cards: ChatCard[] }

/** The server's word on cards: a message that came from the server gets that turn's cards, any other card its status. */
function withCards(messages: Message[], turns: SavedTurn[]): Message[] {
  const ofTurn = new Map(turns.map((t) => [t.id, t.cards]));
  const status = new Map(turns.flatMap((t) => t.cards.map((c) => [c.cardId, c.status] as const)));
  let changed = false;
  const next = messages.map((m) => {
    const cards = (m.cards?.length ? m.cards : ofTurn.get(m.id))?.map((c) => ({ ...c, status: status.get(c.cardId) ?? c.status }));
    if (JSON.stringify(cards ?? []) === JSON.stringify(m.cards ?? [])) return m;
    changed = true;
    return { ...m, cards };
  });
  return changed ? next : messages;
}

const REMOVED_KEY = "compass:ask-removed";
function removedIds(): string[] {
  try { return JSON.parse(localStorage.getItem(`${REMOVED_KEY}:${owner}`) ?? "[]") as string[]; } catch { return []; }
}

/** Brings in the turns the server keeps: conversations held elsewhere (the Buddy drawer, another browser) become chats
 *  here, and a reply that arrived after a reload is added to its question. */
export function mergeServerTurns(turns: SavedTurn[]) {
  if (!owner) return;
  const sessions = new Map<string, SavedTurn[]>();
  for (const t of turns) if (t.sessionId) sessions.set(t.sessionId, [...(sessions.get(t.sessionId) ?? []), t]);
  const asMessage = (t: SavedTurn): Message => ({ id: t.id, role: t.role === "student" ? "user" : "buddy", text: t.text, cards: t.cards });
  const removed = new Set(removedIds());
  let next = getChats();
  let changed = false;
  for (const [sessionId, list] of sessions) {
    const at = Date.parse(list[list.length - 1].at ?? "") || 0;
    const chat = next.find((c) => c.sessionId === sessionId);
    if (!chat) {
      if (removed.has(`srv_${sessionId}`)) continue;
      const title = list.find((t) => t.role === "student")?.text ?? list[0].text;
      next = [...next, { id: `srv_${sessionId}`, sessionId, pinned: false, archived: false, updatedAt: at,
        title: title.length > 38 ? `${title.slice(0, 38)}...` : title, messages: list.map(asMessage) }];
      changed = true;
      continue;
    }
    let messages = chat.messages;
    if (chat.id.startsWith("srv_")) {
      if (list.length > messages.length) messages = list.map(asMessage);
    } else {
      const last = messages[messages.length - 1];
      const i = last?.role === "user" ? list.map((t) => t.role === "student" && t.text === last.text).lastIndexOf(true) : -1;
      if (i >= 0 && list[i + 1]?.role === "buddy") messages = [...messages, asMessage(list[i + 1])];
    }
    messages = withCards(messages, list);
    if (messages !== chat.messages) {
      next = next.map((c) => (c === chat ? { ...c, messages, updatedAt: Math.max(c.updatedAt, at) } : c));
      changed = true;
    }
  }
  if (changed) commit(next);
}

export const addChat = (chat: Chat) => commit([chat, ...getChats()]);
/** Drops this browser's copy of every chat, after the server's copy was erased. */
export const clearChats = (studentId: string) => { bind(studentId); commit([]); };
export const removeChat = (id: string) => {
  // remembered, so the server's copy does not bring a removed chat back
  const sessionId = getChats().find((c) => c.id === id)?.sessionId;
  try { localStorage.setItem(`${REMOVED_KEY}:${owner}`, JSON.stringify([...removedIds(), `srv_${sessionId}`].slice(-200))); } catch { /* not remembered */ }
  commit(getChats().filter((c) => c.id !== id));
};
export const updateChat = (id: string, change: (c: Chat) => Chat) =>
  commit(getChats().map((c) => (c.id === id ? change(c) : c)));

export const appendMessage = (id: string, m: Message) =>
  updateChat(id, (c) => ({ ...c, messages: [...c.messages, m], updatedAt: Date.now() }));
export const dropMessage = (id: string, messageId: string) =>
  updateChat(id, (c) => ({ ...c, messages: c.messages.filter((m) => m.id !== messageId) }));
export const patchMessage = (id: string, messageId: string, patch: Partial<Message>) =>
  updateChat(id, (c) => ({ ...c, messages: c.messages.map((m) => (m.id === messageId ? { ...m, ...patch } : m)) }));
