import { currentView, goalReport } from "@/server/accounts/onboarding";
import { handle } from "@/server/backend/http";

/** The question the onboarding session is on, and the goal accepted so far. */
export async function GET() {
  return handle(async () => {
    const view = await currentView();
    return { view, goal: view.done ? null : await goalReport() };
  });
}
