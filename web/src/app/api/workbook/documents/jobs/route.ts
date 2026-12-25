import { handle } from "@/server/backend/http";
import { listPdfJobs } from "@/server/backend/pdf-jobs";
import { requireStudent } from "@/server/backend/session";

/** The student's PDF uploads still running or finished in the last hour (the top bar picks them up after a reload). */
export async function GET() {
  return handle(async () => ({ jobs: listPdfJobs(await requireStudent()) }));
}
