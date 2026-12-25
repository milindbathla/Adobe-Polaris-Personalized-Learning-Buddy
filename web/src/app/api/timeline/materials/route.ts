import { gateway } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

const at = (sid: string) => `/recommendation/students/${encodeURIComponent(sid)}/materials`;
export interface Material { ref_id: string; title: string; format: string; minutes: number }

/** The material a study block shows for its topic, and the others it can be swapped for (the planner's own ranking). */
export function GET(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const topic = str(new URL(request.url).searchParams.get("topic"), "topic", 80);
    return gateway<{ current: Material | null; alternatives: Material[] }>("GET", `${at(sid)}?topic_id=${encodeURIComponent(topic)}`);
  });
}

/** Body: {topic, to}. Shows another material for that topic. */
export function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    return gateway("POST", `${at(sid)}/swap`, { topic_id: str(b.topic, "topic", 80), to_ref_id: str(b.to, "to", 120) });
  });
}
