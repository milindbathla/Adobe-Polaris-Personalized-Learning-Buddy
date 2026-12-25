import { handle, readBody } from "@/server/backend/http";
import { changeRegistration, registration } from "@/server/backend/registration";
import { requireStudent } from "@/server/backend/session";

/** The courses the student is registered in this term. */
export async function GET() {
  return handle(async () => registration(await requireStudent()));
}

/** Add or drop courses: { courses: [codes], commit: false } previews the replan (PlanDiff); commit: true saves and replans. */
export async function POST(request: Request) {
  return handle(async () => changeRegistration(await requireStudent(), await readBody(request)));
}
