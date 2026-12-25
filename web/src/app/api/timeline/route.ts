import { handle } from "@/server/backend/http";
import { timeline } from "@/server/backend/projections/timeline";
import { requireStudent } from "@/server/backend/session";

/** TL01/TL02: a year either side of now from the calendar, plus the planner's term for each course. */
export function GET() {
  return handle(async () => timeline(await requireStudent()));
}
