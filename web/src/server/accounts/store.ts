/**
 * Demo accounts, server-only. No backend service stores accounts, so they live in .data/accounts.json (gitignored),
 * seeded from test-accounts.json. Passwords are scrypt hashes. One web process, local demo: not production auth.
 */
import { randomBytes, scryptSync, timingSafeEqual } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import seed from "../../../test-accounts.json";

export interface Account {
  email: string;
  /** As the student typed them at sign-up. Kept only here, never sent to the learning service. */
  name?: string;
  rollNumber?: string;
  /** "salt:hash"; university accounts have none (they sign in with a one-time code). */
  passwordHash?: string;
  /** Set once onboarding has committed. */
  studentId?: string;
  /** The onboarding session in progress. */
  onboardingSessionId?: string;
  /** CPI typed on the academic details screen, answered for the student when the chat reaches that question. */
  pendingCpi?: string;
  /** The onboarding session that already holds the read grade sheet, so Continue does not read the file again. */
  sheetSession?: string;
  /** Course corrections from the academic details screen, as the lines the grade sheet confirmation takes. */
  pendingFix?: string[];
  /** Every past course typed on the academic details screen (no grade sheet), as lines the chat's course list takes. */
  pendingCourses?: string[];
}

const FILE = path.join(process.cwd(), ".data", "accounts.json");
const KEY_LENGTH = 32;

export function hashPassword(password: string) {
  const salt = randomBytes(16).toString("hex");
  return `${salt}:${scryptSync(password, salt, KEY_LENGTH).toString("hex")}`;
}

export function passwordMatches(password: string, stored: string | undefined) {
  const [salt, hash] = (stored ?? "").split(":");
  if (!salt || !hash) return false;
  const want = Buffer.from(hash, "hex");
  return want.length === KEY_LENGTH && timingSafeEqual(want, scryptSync(password, salt, KEY_LENGTH));
}

function write(accounts: Account[]) {
  mkdirSync(path.dirname(FILE), { recursive: true });
  writeFileSync(`${FILE}.tmp`, JSON.stringify(accounts, null, 2), { mode: 0o600 });
  renameSync(`${FILE}.tmp`, FILE);
}

function readAll(): Account[] {
  if (!existsSync(FILE)) {
    write(seed.accounts.map(({ email, password, studentId }) => ({ email, studentId, passwordHash: hashPassword(password) })));
  }
  return JSON.parse(readFileSync(FILE, "utf8")) as Account[];
}

export const normalEmail = (email: string) => email.trim().toLowerCase();

export function findAccount(email: string) {
  return readAll().find((a) => a.email === normalEmail(email));
}

/** Creates the account or merges `patch` into it. */
export function saveAccount(email: string, patch: Partial<Omit<Account, "email">>) {
  const accounts = readAll();
  const key = normalEmail(email);
  const i = accounts.findIndex((a) => a.email === key);
  const next = { ...(i < 0 ? {} : accounts[i]), ...patch, email: key } as Account;
  if (i < 0) accounts.push(next);
  else accounts[i] = next;
  write(accounts);
  return next;
}
