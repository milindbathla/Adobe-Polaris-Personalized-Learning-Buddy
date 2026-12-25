import { handle } from "@/server/backend/http";
import { capstones, ensureCapstone } from "@/server/backend/practice";
import { requireStudent } from "@/server/backend/session";

/** D79: the student's capstone projects (the running one first). */
export function GET() {
  return handle(async () => ({ projects: await capstones(await requireStudent()) }));
}

/** The running project; this month's is written when none runs (last month's moves to completed). */
export function POST() {
  return handle(async () => ensureCapstone(await requireStudent()));
}
