import { startExploring } from "@/server/accounts/onboarding";
import { handle } from "@/server/backend/http";

/** "Explore goal paths" from the dashboard: opens the goal questions again for the signed-in student. */
export async function POST() {
  return handle(startExploring);
}
