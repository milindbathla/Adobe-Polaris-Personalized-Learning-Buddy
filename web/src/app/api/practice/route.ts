import { handle, readBody } from "@/server/backend/http";
import { listPractice, practiceCourses, startPractice } from "@/server/backend/practice";
import { requireStudent } from "@/server/backend/session";
import { optId } from "@/server/backend/workbook";

/** D79: the courses a practice set can be opened for and the student's recent sets. */
export function GET(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const code = new URL(request.url).searchParams.get("course") ?? undefined;
    const [courses, sets] = await Promise.all([practiceCourses(sid), listPractice(sid, code && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(code) ? code : undefined)]);
    return { courses, sets: sets.sets };
  });
}

/** Open a practice set for a course (questions from its question bank; never counts towards mastery). */
export function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    return startPractice(sid, b.courseCode as string, optId(b.requestKey, "requestKey"), optId(b.blockEventId, "blockEventId"));
  }, 201);
}
