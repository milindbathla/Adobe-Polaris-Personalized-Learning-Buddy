import { handle, isoWithZone, readBody } from "@/server/backend/http";
import { acceptSuggestion, quizSuggestions } from "@/server/backend/practice";
import { requireStudent } from "@/server/backend/session";
import { optId } from "@/server/backend/workbook";

/** D79: quizzes the planner suggests (not in the weekly plan). */
export function GET() {
  return handle(async () => ({ suggestions: await quizSuggestions(await requireStudent()) }));
}

/** Accept one for a date: a quiz on the Quizzes tab and a fixed test on the calendar. */
export function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    return acceptSuggestion(sid, { courseCode: b.courseCode, skillId: b.skillId, topic: b.topic, title: b.title,
      start: isoWithZone(b.start, "start"), minutes: b.minutes, key: optId(b.requestKey, "requestKey") });
  }, 201);
}
