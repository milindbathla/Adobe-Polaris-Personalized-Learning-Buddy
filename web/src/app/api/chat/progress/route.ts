import { chatAgent } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

/** The chat agent's live status line for this student's turn in progress (docs/CHAT_PROGRESS.md), and the reply so far
 *  while it is being written. */
export async function GET() {
  return handle(async () => {
    const sid = await requireStudent();
    const r = await chatAgent<{ active: boolean; latest: string | null; draft?: string }>("GET", `/api/students/${encodeURIComponent(sid)}/progress`);
    // draft: the reply so far while the model writes it (chat_agent agent._streamer), "" when there is none to show
    return { active: !!r.active, latest: r.latest ?? null, draft: r.draft ?? "" };
  });
}
