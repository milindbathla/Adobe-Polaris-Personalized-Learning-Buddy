import { toCard, type ReplyCard } from "@/server/backend/chat";
import { chatAgent } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

interface Turn { turn_id: string; session_id: string | null; role: "student" | "buddy"; text: string; at: string | null; cards?: ReplyCard[] }

/** C03: the saved chat transcript (the chat agent keeps every turn in Postgres, schema chat), so a reload keeps the chat. */
export async function GET(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const q = new URL(request.url).searchParams;
    const limit = Math.min(200, Math.max(1, Number(q.get("limit")) || 60));
    const before = q.get("before");
    const path = `/api/students/${encodeURIComponent(sid)}/turns?limit=${limit}${before && /^[\w.:-]{1,80}$/.test(before) ? `&before=${encodeURIComponent(before)}` : ""}`;
    const r = await chatAgent<{ turns: Turn[]; more: boolean }>("GET", path);
    return {
      more: r.more,
      turns: r.turns.filter((t) => t.text && !t.text.startsWith("[card ")).map((t) => ({ id: t.turn_id, role: t.role, text: t.text, at: t.at, sessionId: t.session_id, cards: (t.cards ?? []).map(toCard) })),
    };
  });
}
