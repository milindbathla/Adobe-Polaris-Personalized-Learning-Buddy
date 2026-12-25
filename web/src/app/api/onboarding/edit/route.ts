import { editAnswer } from "@/server/accounts/onboarding";
import { handle, readBody, str } from "@/server/backend/http";

export async function POST(request: Request) {
  return handle(async () => editAnswer(str((await readBody(request)).question_id, "question_id", 120)));
}
