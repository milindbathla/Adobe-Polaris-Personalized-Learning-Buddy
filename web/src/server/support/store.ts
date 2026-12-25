/**
 * Issue reports and feedback from Settings > Support, server-only. No backend service takes these, so they live in
 * .data/support.json (gitignored) next to the demo accounts. Nothing is sent anywhere; whoever runs the app reads the
 * file. One web process, local demo.
 */
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";

export type SupportKind = "issue" | "feedback";

export interface SupportItem {
  id: string;
  at: string;
  kind: SupportKind;
  studentId: string;
  /** Issue: the part of the app. Feedback: unused. */
  area?: string;
  /** Feedback: 1 to 5. */
  rating?: number;
  text: string;
  /** The screen the student was on when they opened Settings, if known. */
  page?: string;
}

const FILE = path.join(process.cwd(), ".data", "support.json");

function readAll(): SupportItem[] {
  if (!existsSync(FILE)) return [];
  try {
    return JSON.parse(readFileSync(FILE, "utf8")) as SupportItem[];
  } catch {
    return [];
  }
}

export function addSupportItem(item: Omit<SupportItem, "id" | "at">): SupportItem {
  const saved = { ...item, id: `sup_${randomBytes(6).toString("hex")}`, at: new Date().toISOString() };
  mkdirSync(path.dirname(FILE), { recursive: true });
  writeFileSync(`${FILE}.tmp`, JSON.stringify([...readAll(), saved], null, 2), { mode: 0o600 });
  renameSync(`${FILE}.tmp`, FILE);
  return saved;
}

/** The student's own reports and feedback, newest first. */
export function supportItemsOf(studentId: string): SupportItem[] {
  return readAll().filter((i) => i.studentId === studentId).reverse();
}
