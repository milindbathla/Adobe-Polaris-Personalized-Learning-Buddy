import { handle } from "@/server/backend/http";
import { history } from "@/server/backend/projections/activity";
import { requireStudent } from "@/server/backend/session";

/** AC02: quizzes, plan versions, study blocks done and questions to Buddy, newest first. */
export function GET() {
  return handle(async () => history(await requireStudent()));
}
