import { findAccount, passwordMatches, saveAccount } from "@/server/accounts/store";
import { checkCode, readEmail, seededStudent } from "@/server/accounts/rules";
import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { setSession } from "@/server/backend/session";
import { catalogue } from "@/server/backend/catalogue";
import { programmeTerms } from "@/server/backend/profile";

/**
 * A01 (demo accounts, see server/accounts/store.ts). University emails use the one-time code; a seeded synthetic
 * student's email (s1024@demo.edu) works without signing up. Other emails need the password they signed up with.
 */
export async function POST(request: Request) {
  return handle(async () => {
    const body = await readBody(request);
    const { email, university } = readEmail(body.email);
    let account = findAccount(email);
    if (university) {
      checkCode(body.code);
      if (!account) {
        const studentId = await seededStudent(email);
        if (!studentId) throw new BackendError(404, "NO_ACCOUNT", "No account for this email yet. Create one first.");
        account = saveAccount(email, { studentId });
      }
    } else if (!account || !passwordMatches(String(body.password ?? "").slice(0, 200), account.passwordHash)) {
      throw new BackendError(401, "BAD_CREDENTIALS", "Email or password is wrong.");
    }
    const { studentId, onboardingSessionId } = account;
    await setSession({ email, studentId, onboardingSessionId });
    // Warm what the dashboard reads first (the catalogue and programme length are slow cold), while the page loads.
    if (studentId) { void catalogue().catch(() => undefined); void programmeTerms(); }
    return { next: studentId ? "/dashboard" : "/onboarding" };
  });
}
