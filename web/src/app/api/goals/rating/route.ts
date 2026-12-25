import { gateway } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import type { RatingTopics } from "@/app/api/goals/wizard/route";
import { requireStudent } from "@/server/backend/session";

/** The topics to rate for the goal the student already has (what the Add-a-goal step also gets after setting one). */
export function GET() {
  return handle(async () => {
    const sid = await requireStudent();
    return gateway<RatingTopics>("GET", `/recommendation/students/${encodeURIComponent(sid)}/rating-topics`);
  });
}
