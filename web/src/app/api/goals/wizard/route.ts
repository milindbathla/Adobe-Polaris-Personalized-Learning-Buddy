import { saveLearnerPrefs } from "@/server/backend/learner-prefs";
import { BackendError, gateway } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { goalOptions } from "@/server/backend/projections/dashboard";
import { requireStudent } from "@/server/backend/session";

/* The Add-a-goal screens: list the catalogue goals, set the chosen one, then save ratings and preferences. */

const at = (sid: string) => `/recommendation/students/${encodeURIComponent(sid)}`;

/** A skill to rate. `essential: false` is one of the goal's optional skills, offered to add; `goals` names the goals
 *  that list it. */
export interface RatingSkill { skill_id: string; name: string; essential?: boolean; goals?: string[]; topics: { topic_id: string; title: string }[] }
/** `goal`: the main goal's name (the rating screen opened from the chat or onboarding has no goal step to take it from). */
export interface RatingTopics { skills: RatingSkill[]; optional?: RatingSkill[]; goal?: string | null }

/** The goals the planner can plan towards. */
export function GET() {
  return handle(async () => {
    await requireStudent();
    return goalOptions();
  });
}

/** Body: {goalId, targetDate?}. Makes it the main goal (the engine lists topics only for a set goal) and returns what to rate. */
export function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const body = await readBody(request);
    const id = str(body.goalId, "goalId", 120);
    if (!(await goalOptions()).some((g) => g.id === id)) throw new BackendError(422, "UNKNOWN_GOAL", "Pick one of the listed goals.");
    const record = await gateway<{ summary: { goals?: { goal_id: string }[] } }>("GET", `/assessment/students/${encodeURIComponent(sid)}`);
    // going Back and Continue again must not open the same goal twice
    if (!record.summary.goals?.[0]?.goal_id.includes(id)) {
      const stamp = new Date().toISOString().replace(/\D/g, "").slice(0, 14);
      const due = str(body.targetDate, "targetDate", 10);  // every goal has a deadline
      if (!/^\d{4}-\d\d-\d\d$/.test(due)) throw new BackendError(422, "INVALID_ARGUMENTS", "targetDate must be a date (YYYY-MM-DD).");
      await gateway("POST", `${at(sid)}/goal`, { new_profile_ref: id, new_goal_id: `G_${id}_${stamp}`, target_date: due });
    }
    return gateway<RatingTopics>("GET", `${at(sid)}/rating-topics`);
  });
}

/**
 * Body: {ratings, optional?, hours, windows, formats, frequency}. Ratings first, so the one replan sees them.
 * `optional`: the skill ids of the goal's optional skills the student added; sent whenever they were offered (an
 * empty list is a choice: the optional skills leave the plan).
 */
export function PUT(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const ratings = Array.isArray(b.ratings) ? b.ratings : [];
    // before the ratings: an added optional skill's topics are then the goal's, like the rest
    if (Array.isArray(b.optional)) {
      const ids = b.optional.filter((x): x is string => typeof x === "string").slice(0, 40);
      await gateway("POST", `${at(sid)}/optional-skills`, { skill_ids: ids, replan: false });
    }
    if (ratings.length) await gateway("POST", `${at(sid)}/rating-topics`, { ratings, replan: false });
    const windows = Array.isArray(b.windows) ? b.windows : [];
    const formats = Array.isArray(b.formats) ? b.formats : [];
    const patch: Record<string, unknown> = {};
    if (typeof b.hours === "number") patch.hours_per_week = b.hours;
    if (windows.length) patch.study_windows = windows;
    // as at onboarding (config/thresholds.yaml formats): a format the student did not pick keeps a small weight
    if (formats.length) {
      patch.format_weights = Object.fromEntries(
        ["READING", "VIDEO", "PROBLEM_SET", "CODE", "QUIZ", "MOCK_TEST"].map((f) => [f, formats.includes(f) ? 1 : 0.2]));
    }
    if (Object.keys(patch).length) await gateway("PATCH", `${at(sid)}/preferences`, { patch, replan: false });
    // kept with the student's profile preferences; the planner does not read them
    if (typeof b.frequency === "string" || typeof b.scope === "string") {
      await saveLearnerPrefs(sid, {
        ...(typeof b.frequency === "string" ? { freq: b.frequency } : {}),
        // whether the student asked for this semester only or future semesters too
        ...(b.scope === "This semester only" ? { planScope: "current" } : b.scope ? { planScope: "future" } : {}) });
    }
    return { ok: true };
  });
}
