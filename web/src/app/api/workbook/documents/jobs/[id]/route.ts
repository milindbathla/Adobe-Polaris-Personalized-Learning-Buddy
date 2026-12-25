import { handle } from "@/server/backend/http";
import { getPdfJob } from "@/server/backend/pdf-jobs";
import { requireStudent } from "@/server/backend/session";
import { id } from "@/server/backend/workbook";

/** One background PDF upload (server/backend/pdf-jobs.ts): its stage, and the note and deck once it is done. */
export async function GET(_: Request, { params }: { params: Promise<{ id: string }> }) {
  return handle(async () => getPdfJob(await requireStudent(), id((await params).id, "id")));
}
