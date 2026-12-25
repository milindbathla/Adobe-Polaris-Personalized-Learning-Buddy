/**
 * What the student saves on the Profile, onboarding, Plan and course screens. No backend service stores these, so they live in
 * .data/profiles.json (gitignored) beside the demo accounts, one entry per account email.
 */
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { normalEmail } from "./store";

export const PROFILE_KEYS = ["details", "prefs", "academic", "accepted", "aims", "journey", "topics", "courses"] as const;
export type ProfileKey = (typeof PROFILE_KEYS)[number];
export type ProfileData = Partial<Record<ProfileKey, unknown>>;

const FILE = path.join(process.cwd(), ".data", "profiles.json");

function readAll(): Record<string, ProfileData> {
  return existsSync(FILE) ? (JSON.parse(readFileSync(FILE, "utf8")) as Record<string, ProfileData>) : {};
}

export function readProfileData(email: string): ProfileData {
  return readAll()[normalEmail(email)] ?? {};
}

export function saveProfileData(email: string, key: ProfileKey, value: unknown) {
  const all = readAll();
  const id = normalEmail(email);
  all[id] = { ...all[id], [key]: value };
  mkdirSync(path.dirname(FILE), { recursive: true });
  writeFileSync(`${FILE}.tmp`, JSON.stringify(all, null, 2), { mode: 0o600 });
  renameSync(`${FILE}.tmp`, FILE);
  return all[id];
}
