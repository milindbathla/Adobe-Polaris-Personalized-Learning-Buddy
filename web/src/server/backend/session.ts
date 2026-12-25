/**
 * Demo session. One HttpOnly, SameSite=Lax cookie, HMAC-signed with BUDDY_SESSION_SECRET, holds the account email and
 * either the student id or, until onboarding commits, the onboarding session that will create the student. The browser
 * never sends a student id: every adapter route reads it from here. Local / demo accounts, not production security.
 */
import { createHash, createHmac, randomUUID, timingSafeEqual } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { cookies } from "next/headers";
import { BackendError } from "./client";
import { backendConfig } from "./config";

export const SESSION_COOKIE = "compass_session";
const MAX_AGE = 60 * 60 * 12;

export interface Session {
  /** The signed-in account (server/accounts/store.ts). */
  email?: string;
  studentId?: string;
  onboardingSessionId?: string;
  /** Names this sign-in, so logout can end it. */
  sid?: string;
}

function sign(payload: string) {
  return createHmac("sha256", backendConfig.sessionSecret).update(payload).digest("base64url");
}

export function encodeSession(s: Session) {
  const payload = Buffer.from(JSON.stringify(s)).toString("base64url");
  return `${payload}.${sign(payload)}`;
}

export function decodeSession(value: string | undefined): Session | null {
  if (!value) return null;
  const [payload, sig] = value.split(".");
  if (!payload || !sig) return null;
  const want = Buffer.from(sign(payload));
  const got = Buffer.from(sig);
  if (want.length !== got.length || !timingSafeEqual(want, got)) return null;
  try {
    const s = JSON.parse(Buffer.from(payload, "base64url").toString()) as Session;
    return typeof s === "object" && s ? s : null;
  } catch {
    return null;
  }
}

/* Logged-out sign-ins, kept until their cookies would have expired anyway. */
const REVOKED = path.join(process.cwd(), ".data", "revoked-sessions.json");
const revoked = (): Record<string, number> => (existsSync(REVOKED) ? JSON.parse(readFileSync(REVOKED, "utf8")) : {});
/** Cookies issued before `sid` existed are named by a hash of their value. */
const keyOf = (value: string, s: Session) => s.sid ?? createHash("sha256").update(value).digest("hex");

async function current() {
  const value = (await cookies()).get(SESSION_COOKIE)?.value;
  const s = decodeSession(value);
  return value && s && !revoked()[keyOf(value, s)] ? { value, s } : null;
}

export async function getSession(): Promise<Session | null> {
  return (await current())?.s ?? null;
}

/** Only callable from a Route Handler or Server Function (cookies can't be set while rendering). */
export async function setSession(s: Session) {
  // Re-binding the same account keeps its id, so logout also ends the earlier cookie.
  const before = (await current())?.s;
  const sid = (before?.email === s.email && before?.sid) || randomUUID();
  (await cookies()).set(SESSION_COOKIE, encodeSession({ ...s, sid }), {
    httpOnly: true, sameSite: "lax", path: "/", maxAge: MAX_AGE, secure: process.env.NODE_ENV === "production",
  });
}

export async function clearSession() {
  const now = Date.now();
  const live = await current();
  if (live) {
    const kept = Object.fromEntries(Object.entries(revoked()).filter(([, until]) => until > now));
    kept[keyOf(live.value, live.s)] = now + MAX_AGE * 1000;
    mkdirSync(path.dirname(REVOKED), { recursive: true });
    writeFileSync(`${REVOKED}.tmp`, JSON.stringify(kept), { mode: 0o600 });
    renameSync(`${REVOKED}.tmp`, REVOKED);
  }
  (await cookies()).delete(SESSION_COOKIE);
}

/** The bound student; throws 401 when there is none (the adapter turns it into a JSON error). */
export async function requireStudent(): Promise<string> {
  const s = await getSession();
  if (!s?.studentId) throw new BackendError(401, "UNAUTHENTICATED", "Log in to continue.");
  return s.studentId;
}
