import { PROFILE_KEYS, readProfileData, saveProfileData, type ProfileKey } from "@/server/accounts/profile-data";
import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { readLearnerPrefs, saveLearnerPrefs } from "@/server/backend/learner-prefs";
import { getSession, requireStudent } from "@/server/backend/session";
import { saveAccount } from "@/server/accounts/store";

const MAX_CHARS = 20_000;

async function email() {
  const s = await getSession();
  if (!s?.email) throw new BackendError(401, "UNAUTHENTICATED", "Log in to continue.");
  return s.email;
}

/** What the signed-in account has saved (server/accounts/profile-data.ts), with the preferences from the student's backend record. */
export function GET() {
  return handle(async () => {
    const who = await email();
    const sid = (await getSession())?.studentId;  // none until onboarding has committed: nothing to read yet
    return { ...readProfileData(who), ...(sid ? { prefs: await readLearnerPrefs(sid) } : {}) };
  });
}

/** Body: {key, value}. Replaces that one section. */
export function PUT(request: Request) {
  return handle(async () => {
    const who = await email();
    const { key, value } = await readBody(request);
    if (!PROFILE_KEYS.includes(key as ProfileKey) || value === undefined || JSON.stringify(value).length > (key === "topics" ? 5 * MAX_CHARS : MAX_CHARS)) {
      throw new BackendError(422, "INVALID_ARGUMENTS", "That couldn’t be saved: check what you entered.");
    }
    if (key === "prefs") return { prefs: await saveLearnerPrefs(await requireStudent(), value as Record<string, unknown>) };
    // the name is the account's: the sidebar and chat read it from there. The email is the sign-in, so it stays.
    if (key === "details" && typeof (value as { name?: unknown }).name === "string" && (value as { name: string }).name.trim()) {
      saveAccount(who, { name: (value as { name: string }).name.trim() });
    }
    return saveProfileData(who, key as ProfileKey, value);
  });
}
