import { handle } from "@/server/backend/http";
import { teachbackView } from "@/server/backend/quizbook";
import { requireStudent } from "@/server/backend/session";

/** A teach-back's questions, written by the assessment engine (503 + retry while they are being written). */
export async function GET(_: Request, { params }: { params: Promise<{ quizId: string }> }) {
  return handle(async () => teachbackView(await requireStudent(), (await params).quizId));
}
