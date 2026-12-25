/** Opens the Ask Polaris modal (features/ask-buddy/ask-buddy.tsx) from any Ask box, with the screen's context. */
export type BuddyScreen = "CHAT" | "PLAN" | "CALENDAR" | "MEMORY_PANEL" | "ASSESSMENT";

export interface BuddyAsk {
  text?: string;
  screen?: BuddyScreen;
  /** A canonical id the question is about (course code, plan item rec_id, event id), sent as ui_context. */
  selectedRef?: string;
  /** A scoped box ("Tweak with Buddy" on one plan item): the item the question is about by default. */
  scope?: BuddyScope;
  /** A file attached to this question: a PDF already stored as a note (noteId), or a text file's contents. */
  attachment?: Attachment;
}

export interface BuddyScope {
  kind: "Skill" | "Course" | "Topic" | "Block" | "Resource" | "Semester" | "Goal" | "Other";
  title: string; ref?: string; courseCode?: string; skillId?: string; eventId?: string;
  start?: string; end?: string; parents?: string[]; resources?: string[];
}

export interface Attachment { name: string; noteId?: string; text?: string }

export const BUDDY_EVENT = "buddy:ask";

export function askBuddy(ask: BuddyAsk = {}) {
  window.dispatchEvent(new CustomEvent<BuddyAsk>(BUDDY_EVENT, { detail: ask }));
}

/** A short-term goal typed on the Add-a-goal screen, waiting for the dashboard to put it to the chat. */
export const SHORT_GOAL_KEY = "buddy:short-goal";
