import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { courseTopics, offeringTimes } from "@/server/backend/projections/semesters";
import { requireStudent } from "@/server/backend/session";

/** Topics and class times of one course (?code=&term=), for the Plan screen's panel and course search. */
export function GET(request: Request) {
  return handle(async () => {
    await requireStudent();
    const q = new URL(request.url).searchParams;
    const code = (q.get("code") ?? "").toUpperCase();
    if (!/^[A-Z]{2,4}\d{3}[A-Z]?$/.test(code)) throw new BackendError(422, "INVALID_ARGUMENTS", "code is malformed");
    const [topics, meetings] = await Promise.all([courseTopics(code), offeringTimes(q.get("term") ?? "", code)]);
    return { topics, meetings };
  });
}
