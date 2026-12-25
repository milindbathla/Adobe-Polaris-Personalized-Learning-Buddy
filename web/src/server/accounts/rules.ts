import { emailProblem, UNIVERSITY_RE } from "@/features/auth/validation";
import { BackendError, gateway } from "@/server/backend/client";

/** Prototype one-time code: no email is sent. */
const CODE = "123456";

export function readEmail(v: unknown) {
  const email = typeof v === "string" ? v.trim().toLowerCase() : "";
  const problem = email.length > 120 ? "Enter a valid email." : emailProblem(email);
  if (problem) throw new BackendError(422, "INVALID_ARGUMENTS", problem);
  return { email, university: UNIVERSITY_RE.test(email) };
}

/** The name and roll number typed at sign-up; anything malformed is dropped, a missing value stays unset. */
export function readDetails(body: Record<string, unknown>) {
  const name = typeof body.name === "string" ? body.name.replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim().slice(0, 80) : "";
  const roll = typeof body.rollNumber === "string" ? body.rollNumber.trim() : "";
  return {
    ...(name.length >= 2 ? { name } : {}),
    ...(/^[A-Za-z0-9-]{4,20}$/.test(roll) ? { rollNumber: roll } : {}),
  };
}

/** The demo code and the seeded students work in development, or in a build started with DEMO_LOGIN=1. */
export const demoLogin = () => process.env.NODE_ENV !== "production" || process.env.DEMO_LOGIN === "1";

export function checkCode(code: unknown) {
  if (!demoLogin()) throw new BackendError(503, "CODE_LOGIN_OFF", "Sign-in with an email code is not switched on here.");
  if (code !== CODE) throw new BackendError(401, "WRONG_CODE", "That code isn’t right.");
}

/** A seeded synthetic student named by the email: "s1024@…" is S1024. */
export async function seededStudent(email: string) {
  if (!demoLogin() || !email.endsWith("@demo.edu")) return undefined;
  const id = email.split("@")[0].toUpperCase();
  if (!/^[A-Z0-9_-]{1,64}$/.test(id)) return undefined;
  const { students } = await gateway<{ students: string[] }>("GET", "/recommendation/students");
  return students.includes(id) ? id : undefined;
}
