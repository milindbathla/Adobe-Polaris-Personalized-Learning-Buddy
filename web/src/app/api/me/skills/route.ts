import { gateway } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

interface Signal { skill: string; skill_name: string; p_mastery: number; n_attempts_total: number }

/**
 * Skills the student has actually been assessed on: only those with graded answers count. A prior or a
 * self-rating is not an assessment, so it never comes back as one.
 */
export function GET() {
  return handle(async () => {
    const sid = encodeURIComponent(await requireStudent());
    const r = await gateway<{ skills: Signal[] }>("GET", `/assessment/students/${sid}/signals`);
    const assessed = (r.skills ?? []).filter((s) => s.n_attempts_total > 0)
      .sort((a, b) => b.p_mastery - a.p_mastery)
      .map((s) => ({ name: s.skill_name, percent: Math.round(s.p_mastery * 100), answers: s.n_attempts_total }));
    return { assessed };
  });
}
