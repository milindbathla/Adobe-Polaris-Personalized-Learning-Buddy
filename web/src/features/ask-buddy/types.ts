/** One saved Ask Buddy conversation. The transcript is kept in this browser (see store.ts). */
export interface Chat {
  id: string;
  /** Sent with every turn so the orchestrator keeps this conversation's context apart from the others. */
  sessionId: string;
  title: string;
  pinned: boolean;
  archived: boolean;
  /** Epoch ms of the last message; decides the history group (Today, Yesterday, ...). */
  updatedAt: number;
  messages: Message[];
}

export interface Message {
  id: string;
  role: "user" | "buddy";
  text: string;
  /** A file the student attached to this question. */
  file?: { name: string; noteId?: string };
  /** A short key/value list under the answer (for example a week plan). */
  items?: { k: string; v: string }[];
  /** Follow-up buttons; pressing one sends its label as the next question. */
  chips?: string[];
  returnLine?: string | null;
  /** Source documents the orchestrator's answer was based on. */
  sources?: string[];
  cards?: ChatCard[];
  /** The option the student chose on this message's card. */
  answered?: string;
  feedback?: "up" | "down";
}

export interface ChatCard {
  cardId: string;
  title: string;
  lines: string[];
  label: string | null;
  options: { id: string; label: string }[];
  /** Read back from the server: anything but "proposed" is closed and shows no buttons. */
  status?: "proposed" | "applied" | "declined" | "expired" | "failed" | "undone";
}

/** The orchestrator's reply to /api/chat/turn and /api/chat/cards/:id (same shape the Buddy drawer uses). */
export interface ChatReply {
  turnId: string | null;
  text: string;
  returnLine: string | null;
  createdAt: string;
  citations: { id: string; source: string }[];
  cards: (ChatCard & { kind: string; expiresAt: string })[];
  clientActions?: unknown[];
}
