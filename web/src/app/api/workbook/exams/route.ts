import { BackendError } from "@/server/backend/client";
import { handle, isoWithZone, readBody, str } from "@/server/backend/http";
import { addExam } from "@/server/backend/projections/timeline";
import { exams } from "@/server/backend/projections/workbook";
import { requireStudent } from "@/server/backend/session";

/** WB05: upcoming tests and exams (course, institute, competitive, added by the student or scheduled by the agent),
 *  with readiness from mastery and the study blocks scheduled before each. */
export function GET() {
  return handle(async () => exams(await requireStudent()));
}

/** WORK-026: the student adds an exam; the planner makes room to prepare for it. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const start = isoWithZone(b.start, "start");
    const end = isoWithZone(b.end, "end");
    if (Date.parse(end) <= Date.parse(start)) throw new BackendError(422, "INVALID_ARGUMENTS", "The end must be after the start.");
    if (Date.parse(start) < Date.now() - 86_400_000) throw new BackendError(422, "INVALID_ARGUMENTS", "The exam can’t be in the past.");
    const courseCode = typeof b.courseCode === "string" && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(b.courseCode) ? b.courseCode : undefined;
    return addExam(sid, { title: str(b.title, "title", 120), start, end, courseCode });
  }, 201);
}
