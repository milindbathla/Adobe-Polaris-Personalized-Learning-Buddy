import { handle } from "@/server/backend/http";
import { course } from "@/server/backend/projections/course";
import { requireStudent } from "@/server/backend/session";

/** COURSE-001 / R06: catalogue record, syllabus and plan placement for one course. */
export async function GET(_: Request, { params }: { params: Promise<{ code: string }> }) {
  return handle(async () => course(await requireStudent(), (await params).code));
}
