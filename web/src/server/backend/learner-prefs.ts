import { gateway } from "./client";

const at = (sid: string) => `/recommendation/students/${encodeURIComponent(sid)}/preferences`;
type Held = { preferences: { profile_prefs?: Record<string, unknown> } };

/** What Profile > Preferences holds. It lives with the student's preferences so the chat knows it; the planner never reads it. */
export async function readLearnerPrefs(sid: string) {
  return (await gateway<Held>("PATCH", at(sid), { patch: {}, replan: false })).preferences.profile_prefs ?? {};
}

/** Merges `part` into it. Never replans. */
export async function saveLearnerPrefs(sid: string, part: Record<string, unknown>) {
  const kept = { ...(await readLearnerPrefs(sid)), ...part };
  await gateway("PATCH", at(sid), { patch: { profile_prefs: kept }, replan: false });
  return kept;
}
