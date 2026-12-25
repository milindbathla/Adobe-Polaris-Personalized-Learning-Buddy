import { createHash } from "node:crypto";
import { BackendError, gateway } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import type { SkillSuggestions } from "@/features/roadmap/types";

const path = (sid: string, tail: string) => `/recommendation/students/${encodeURIComponent(sid)}/${tail}`;
const read = (sid: string) => gateway<SkillSuggestions>("GET", path(sid, "skill-suggestions"));
const slow = { timeoutMs: 120_000 };

const ids = (v: unknown) => {
  const list = Array.isArray(v) ? v : [];
  if (list.length > 50 || !list.every((x) => typeof x === "string" && /^[A-Za-z0-9_.:-]+$/.test(x))) throw new BackendError(422, "INVALID_ARGUMENTS", "skill ids are malformed");
  return list as string[];
};

/** Skills the student can add now (Goals tab). */
export async function GET() {
  return handle(async () => read(await requireStudent()));
}

type Saved = { replan?: { committed: boolean } };
type Goal = { goal_id: string; skills: { skill_id: string; target_level: number }[]; target_date: string };

/** The skills added with a finish-by date, as one short-term goal (D129), each at the level its gap is measured to.
 *  The same save sent twice (same saveKey and content) makes the same goal_id. */
async function shortGoal(sid: string, add: string[], targetDate: string, saveKey: string): Promise<Goal> {
  const { gaps } = await gateway<{ gaps: { skill_id: string; target: number }[] }>("GET", path(sid, "gaps"));
  // gaps leaves excluded skills out; a skill being added again is never offered while excluded
  const skills = add.map((id) => {
    const gap = gaps.find((g) => g.skill_id === id);
    if (!gap) throw new BackendError(422, "INVALID_ARGUMENTS", "That skill is no longer needed. Cancel changes and try again.");
    return { skill_id: id, target_level: gap.target };
  });
  const goal_id = `short_web_${createHash("sha1").update(`${saveKey}|${[...add].sort().join()}|${targetDate}`).digest("hex").slice(0, 16)}`;
  return { goal_id, skills, target_date: targetDate };
}

/** Saves the goal and replans. A repeat is refused by the planner: then only the replan is run, to report how it went. */
async function addGoal(sid: string, goal: Goal): Promise<boolean> {
  try {
    const r = await gateway<Saved>("POST", path(sid, "goals/short"), goal, slow);
    return !!r.replan?.committed;
  } catch (e) {
    if (!(e instanceof BackendError && e.message.includes("already exists"))) throw e;
    return (await gateway<{ committed: boolean }>("POST", path(sid, "replan"), { event: "goal.changed", include_plan: false }, slow)).committed;
  }
}

/** Save the skills added to and removed from the plan; the planner replans. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const body = await readBody(request);
    const add = ids(body.add), remove = ids(body.remove);
    const targetDate = add.length ? str(body.targetDate, "A finish-by date", 10) : "";
    // checked before anything is written: a removal must not be saved when the added skills would be refused
    if (add.length && !(/^\d{4}-\d{2}-\d{2}$/.test(targetDate) && targetDate >= new Date().toLocaleDateString("en-CA"))) {
      throw new BackendError(422, "INVALID_ARGUMENTS", "Pick a finish-by date from today onwards.");
    }
    const goal = add.length ? await shortGoal(sid, add, targetDate, str(body.saveKey, "saveKey", 80)) : null;
    const now = await read(sid);
    const excluded = [...new Set([...now.excluded_skills, ...remove])].filter((k) => !add.includes(k));
    // The planner saves first and keeps replanning after we stop waiting: a timeout of the last write is not a failure.
    let lastSent = !goal;
    try {
      let planUpdated = true;
      if (remove.length || excluded.length !== now.excluded_skills.length) {
        // with skills to add, their save replans once for both
        const r = await gateway<Saved>("PATCH", path(sid, "preferences"), { patch: { excluded_skills: excluded }, replan: !goal }, slow);
        if (!goal) planUpdated = !!r.replan?.committed;
      }
      if (goal) {
        lastSent = true;
        planUpdated = await addGoal(sid, goal);
      }
      return { planUpdated, replanning: false };
    } catch (e) {
      if (lastSent && e instanceof BackendError && e.code === "BACKEND_TIMEOUT") return { planUpdated: false, replanning: true };
      throw e;
    }
  });
}
