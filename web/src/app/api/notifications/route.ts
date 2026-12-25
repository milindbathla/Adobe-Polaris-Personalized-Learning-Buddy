import { handle } from "@/server/backend/http";
import { notifications } from "@/server/backend/projections/activity";
import { requireStudent } from "@/server/backend/session";

/** NT01 (read side): plan changes and tests due in the next week. Read state is kept in the browser only. */
export function GET() {
  return handle(async () => notifications(await requireStudent()));
}
