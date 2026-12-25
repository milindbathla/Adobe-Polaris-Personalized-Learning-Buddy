import { handle } from "@/server/backend/http";
import { todoRows } from "@/server/backend/projections/activity";
import { requireStudent } from "@/server/backend/session";

/** DASH-011: tests and assignments on the calendar in the next 30 days, and the student's own open to-dos. */
export function GET() {
  return handle(async () => todoRows(await requireStudent()));
}
