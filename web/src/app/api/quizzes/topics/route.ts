import { gateway } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { practiceCourses } from "@/server/backend/practice";
import { currentPlan } from "@/server/backend/profile";
import { requireStudent } from "@/server/backend/session";

export interface TopicHit { course_code: string; course_title: string; topic: string; skill_id: string; skill_name: string; yours: boolean }

/** "+ New quiz": syllabus topics matching what the student typed (the assessment KB; no model), their own courses
 *  first. A quiz on a hit is written on exactly that topic. */
export async function GET(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const q = (new URL(request.url).searchParams.get("q") ?? "").trim().slice(0, 120);
    if (q.length < 2) return { hits: [] as TopicHit[] };
    const [plan, registered] = await Promise.all([currentPlan(sid).catch(() => null), practiceCourses(sid)]);
    const prefer = [...new Set([...registered, ...(plan?.plan.semester_plan.terms ?? []).flatMap((t) => t.courses.map((c) => c.code))])];
    // the search only boosts preferred courses, so another course can still outscore the ones being taken now:
    // ask for more than is shown and put the registered courses' hits first (each group keeps the search's order)
    const r = await gateway<{ hits: TopicHit[] }>("POST", "/assessment/topics/search", { query: q, prefer, limit: 30 });
    const taking = (h: TopicHit) => Number(registered.includes(h.course_code));
    return { hits: r.hits.sort((a, b) => taking(b) - taking(a)).slice(0, 10) };
  });
}
