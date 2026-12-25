import { handle } from "@/server/backend/http";
import { memory } from "@/server/backend/projections/activity";
import { requireStudent } from "@/server/backend/session";

/** "What Buddy knows": the orchestrator's memory panel for the signed-in student. */
export function GET() {
  return handle(async () => memory(await requireStudent()));
}
