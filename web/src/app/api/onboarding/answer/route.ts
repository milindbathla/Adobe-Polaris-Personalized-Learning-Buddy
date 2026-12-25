import { sendAnswer } from "@/server/accounts/onboarding";
import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";

export async function POST(request: Request) {
  return handle(async () => {
    const body = await readBody(request);
    const selected = Array.isArray(body.selected) ? body.selected : [];
    if (selected.length > 30 || !selected.every((v) => typeof v === "string" && v.length <= 200)) {
      throw new BackendError(422, "INVALID_ARGUMENTS", "selected must be a list of option values");
    }
    const text = (v: unknown) => (typeof v === "string" && v.trim() ? v.trim().slice(0, 2000) : undefined);
    return sendAnswer({ question_id: str(body.question_id, "question_id", 120), selected: selected as string[], other_text: text(body.other_text), value: text(body.value) });
  });
}
