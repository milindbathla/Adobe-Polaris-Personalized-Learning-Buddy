import { handle, readBody } from "@/server/backend/http";
import { addPastSemester } from "@/server/backend/past-semester";
import { requireStudent } from "@/server/backend/session";

/** Courses the student types in for an earlier semester that has no record: { semester, courses: [{ code, grade }] }. */
export async function POST(request: Request) {
  return handle(async () => addPastSemester(await requireStudent(), await readBody(request)));
}
