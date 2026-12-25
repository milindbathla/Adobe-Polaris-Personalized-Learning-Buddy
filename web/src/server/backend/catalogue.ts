/** KB catalogue lookups (course titles, goal and skill names), cached for a few minutes per server process.
 *  Admin edits reach the UI within the TTL; the engines themselves always read the live KB. */
import { courseTitleCase } from "@/lib/course-title";
import { gateway } from "./client";

const TTL_MS = 5 * 60 * 1000;

export interface CatalogueCourse { code: string; title: string; credits: number; type: string; offered_in: string[] }
export interface GoalProfile { id: string; name: string; tags: string[]; requirements: { skill_id: string; target_level: number; essential: boolean }[] }
export interface Skill { id: string; name: string; kind: string; levels: number }

export interface Lecture { id: string; title: string; url: string | null }

interface Catalogue { at: number; courses: Map<string, CatalogueCourse>; goals: Map<string, GoalProfile>; skills: Map<string, Skill>; lectures: Map<string, Lecture> }

let cache: Catalogue | null = null;
let loading: Promise<Catalogue> | null = null;

async function load(): Promise<Catalogue> {
  const [c, g, s, r] = await Promise.all([
    gateway<{ courses: CatalogueCourse[] }>("GET", "/recommendation/catalogue/courses"),
    gateway<{ goals: GoalProfile[] }>("GET", "/recommendation/catalogue/goals"),
    gateway<{ skills: Skill[] }>("GET", "/recommendation/catalogue/skills"),
    // NPTEL names and links are extras: without them the screens still work
    gateway<{ resources: Lecture[] }>("GET", "/recommendation/catalogue/resources").catch(() => ({ resources: [] as Lecture[] })),
  ]);
  return {
    at: Date.now(),
    courses: new Map(c.courses.map((x) => [x.code, { ...x, title: courseTitleCase(x.title) }])),
    goals: new Map(g.goals.map((x) => [x.id, x])),
    skills: new Map(s.skills.map((x) => [x.id, x])),
    lectures: new Map(r.resources.map((x) => [x.id, x])),
  };
}

export async function catalogue(): Promise<Catalogue> {
  if (cache && Date.now() - cache.at < TTL_MS) return cache;
  loading ??= load().finally(() => { loading = null; });
  const fresh = await loading;
  cache = fresh;
  return fresh;
}

/** The video of an NPTEL lecture a study block is for; nothing for other blocks. The calendar often keeps no
 *  reference, so a block is also matched by its title, which is the lecture's own. */
export function lectureUrl(lectures: Map<string, Lecture>, refId?: string | null, title?: string) {
  let found = refId?.startsWith("nptel:") ? lectures.get(refId) : undefined;
  if (!found && title?.includes("(NPTEL), lecture ")) found = [...lectures.values()].find((x) => x.title === title);
  return found?.url?.startsWith("https://") ? found.url : undefined;
}

export async function courseTitle(code: string) {
  return (await catalogue()).courses.get(code)?.title ?? code;
}

/** A skill id the catalogue does not know ("cs_equipment_and_integrated_circuits") shown as words, never as the raw id. */
export function readableSkill(id: string): string {
  const words = id.replace(/^(sk|nc|cs)_/, "").replace(/_+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : id;
}

export async function skillName(id: string | null | undefined) {
  if (!id) return null;
  return (await catalogue()).skills.get(id)?.name ?? readableSkill(id);
}
