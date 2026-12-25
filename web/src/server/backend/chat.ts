/** Chat adapter (C01/C02) over the orchestrator. The student id comes from the session, never from the browser. */
export type Screen = "CHAT" | "PLAN" | "CALENDAR" | "MEMORY_PANEL" | "ASSESSMENT";
export const SCREENS: Screen[] = ["CHAT", "PLAN", "CALENDAR", "MEMORY_PANEL", "ASSESSMENT"];

export interface ReplyCard {
  card_id: string;
  title: string;
  summary_lines: string[];
  options: { option_id: string; label: string }[];
  expires_at: string;
  kind: "CONFIRM" | "UNDO" | "FOLLOW_UP" | "TYPED";
  label: string | null;
  tier: string;
  source: string;
  /** Only on a card read back from the transcript: where it stands now. */
  status?: "proposed" | "applied" | "declined" | "expired" | "failed" | "undone";
}

export interface ClientAction {
  type: string;
  action: string;
  [k: string]: unknown;
}

export interface Reply {
  msg_id: string;
  turn_id: string | null;
  session_id: string;
  text: string;
  cards: ReplyCard[];
  client_actions?: ClientAction[];
  citations: Record<string, string>[];
  return_line: string | null;
  created_at: string;
}

export const toCard = (c: ReplyCard) => ({ cardId: c.card_id, title: c.title, lines: c.summary_lines, kind: c.kind,
  label: c.label, expiresAt: c.expires_at, options: c.options.map((o) => ({ id: o.option_id, label: o.label })), status: c.status });

/** Only what the chat UI renders; internal plan diffs and envelope fields stay on the server. */
export function toChat(r: Reply) {
  return {
    turnId: r.turn_id, text: r.text, returnLine: r.return_line, createdAt: r.created_at,
    citations: r.citations.map((c) => ({ id: c.fact_id ?? c.id ?? "", source: c.source ?? "" })),
    cards: r.cards.map(toCard),
    clientActions: Array.isArray(r.client_actions) ? r.client_actions : [],
  };
}

export function sessionIdOk(v: unknown): v is string {
  return typeof v === "string" && /^s_web_[a-z0-9]{6,40}$/.test(v);
}
