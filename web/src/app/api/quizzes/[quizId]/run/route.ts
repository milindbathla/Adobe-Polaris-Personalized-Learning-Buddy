import { handle, readBody } from "@/server/backend/http";
import { runSamples } from "@/server/backend/quizbook";
import { requireStudent } from "@/server/backend/session";

/** Run one code answer against the question's visible sample tests (the hidden tests run only on submit). */
export async function POST(request: Request, { params }: { params: Promise<{ quizId: string }> }) {
  return handle(async () => {
    await requireStudent();
    return runSamples((await params).quizId, await readBody(request));
  });
}
