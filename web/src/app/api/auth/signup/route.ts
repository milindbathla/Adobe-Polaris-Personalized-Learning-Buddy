import { findAccount, hashPassword, saveAccount } from "@/server/accounts/store";
import { checkCode, readDetails, readEmail, seededStudent } from "@/server/accounts/rules";
import { BackendError } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { setSession } from "@/server/backend/session";

/** A02: creates a demo account and signs it in, with no student until onboarding commits. */
export async function POST(request: Request) {
  return handle(async () => {
    const body = await readBody(request);
    const { email, university } = readEmail(body.email);
    const taken = async () => {
      if (findAccount(email) || (university && (await seededStudent(email)))) {
        throw new BackendError(409, "ACCOUNT_EXISTS", "This email already has an account. Log in instead.");
      }
    };
    // Before a code is sent: the address is well formed (readEmail) and not already registered. No code needed yet.
    if (body.precheck === true) {
      if (body.kind === "password" && university) throw new BackendError(422, "INVALID_ARGUMENTS", "For a university address, go back and choose “Continue with university email”.");
      await taken();
      return { free: true };
    }
    checkCode(body.code);
    // Asked right after the code is verified, so an existing account is not reported only at the very end.
    if (body.check === true) {
      await taken();
      return { free: true };
    }
    const password = typeof body.password === "string" ? body.password : "";
    const withPassword = body.kind === "password";
    if (withPassword && !(password.length >= 8 && password.length <= 200 && /[a-z]/.test(password) &&
      /[A-Z]/.test(password) && /\d/.test(password) && /[^A-Za-z0-9]/.test(password))) {
      throw new BackendError(422, "INVALID_ARGUMENTS", "The password doesn’t meet the rules.");
    }
    if (!withPassword && !university) throw new BackendError(422, "INVALID_ARGUMENTS", "Use your university email.");
    // A password account on a university address would be bypassed by the one-time code login.
    if (withPassword && university) throw new BackendError(422, "INVALID_ARGUMENTS", "Use “Continue with university email” for this address.");
    await taken();
    saveAccount(email, { ...readDetails(body), ...(withPassword ? { passwordHash: hashPassword(password) } : {}) });
    await setSession({ email });
    return { next: "/onboarding" };
  }, 201);
}
