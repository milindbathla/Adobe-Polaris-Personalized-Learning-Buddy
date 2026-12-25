import { BackendError, gateway } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

interface Replan {
  committed?: boolean;
  validation?: { code?: string; message?: string }[];
  plan?: { semester_plan?: { solver_status?: string } };
}

/** "Plan my courses": the semester plan only (plan.requested). The week is built by its own step.
 *  A plan the checks refuse is not saved: say so, never answer ok (the screen would just show the button again). */
export function POST() {
  return handle(async () => {
    const sid = await requireStudent();
    const r = await gateway<Replan>("POST", `/recommendation/students/${encodeURIComponent(sid)}/replan`,
      { event: "plan.requested", include_plan: false }, { timeoutMs: 120_000 });
    if (r?.committed === false) {
      const why = (r.validation ?? []).map((v) => v.message).filter(Boolean).slice(0, 3).join("; ");
      throw new BackendError(422, "PLAN_REFUSED",
        "Your courses couldn't be planned: no course plan for your remaining semesters passes the degree rules."
        + (why ? ` What blocked it: ${why}` : ""));
    }
    return { ok: true };
  });
}
