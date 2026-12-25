import { chatAgent, orchestrator } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

/** Everything Buddy remembers about the signed-in student (the orchestrator's own export), plus the chats the chat
 *  agent keeps, oldest first. */
export function GET() {
  return handle(async () => {
    const student = `/api/students/${encodeURIComponent(await requireStudent())}`;
    const memory = await orchestrator<Record<string, unknown>>("GET", `${student}/memory/export`);
    const chats: { turn_id: string }[] = [];
    for (let before = ""; ;) {
      const page = await chatAgent<{ turns: { turn_id: string }[]; more: boolean }>("GET", `${student}/turns?limit=200${before}`);
      chats.unshift(...page.turns);
      if (!page.more || !page.turns.length) break;
      before = `&before=${encodeURIComponent(page.turns[0].turn_id)}`;
    }
    return { ...memory, chats };
  });
}
