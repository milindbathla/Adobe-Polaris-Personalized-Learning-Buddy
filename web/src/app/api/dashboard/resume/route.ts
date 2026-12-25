import { handle } from "@/server/backend/http";
import { resume } from "@/server/backend/projections/dashboard";
import { requireStudent } from "@/server/backend/session";

/** DASH-002 / AC01: recent quiz sessions and the next study block. */
export function GET() {
  return handle(async () => resume(await requireStudent()));
}
