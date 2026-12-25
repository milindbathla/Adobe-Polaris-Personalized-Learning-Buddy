/** The courses a student is registered in this term: view them, search the catalogue, and add or drop one. A change
 *  is checked against the registration rules and previewed (the planner's dry run returns the PlanDiff it would
 *  cause), then committed, which replans. */
import { clashes } from "@/features/roadmap/semesters/shared";
import { BackendError, gateway } from "./client";
import { catalogue } from "./catalogue";
import { currentPlan, profile } from "./profile";
import { lectureSections } from "./projections/semesters";
import { coursesLocked, semesterWindow } from "@/lib/term-dates";

const R = (sid: string) => `/recommendation/students/${encodeURIComponent(sid)}`;

interface Record_ { current_term: string; current: { code: string; credits: number }[]; completed: { code: string }[] }
interface Diff {
  courses_added: { code: string; term: string }[]; courses_removed: { code: string; term: string }[];
  courses_moved: { code: string; from_term: string; to_term: string }[]; credit_load_delta: Record<string, number>;
  explanations?: string[];
}
interface Replan { committed: boolean; plan_version?: number; validation_ok?: boolean; diff?: Diff;
  validation?: { message?: string }[]; plan?: { semester_plan: { terms: { term: string; courses: { code: string }[] }[] } } }
/** The backend's rule check of a student's own change; `before` is what the semester card showed. */
interface Check { before: string[]; problems: { courses: string[]; message: string }[]; warnings: string[] }
interface Update { replan?: Replan; registration?: Check }

export interface RegisteredCourse { code: string; title: string; credits: number }
export interface Registration {
  term: string; semester: number | null; courses: RegisteredCourse[];
  /** The semester's dates and whether its courses are locked (registration closes REGISTRATION_DAYS after it starts). */
  window: { start: string; end: string; registrationEnds: string; state: "before" | "registration" | "locked" | "after"; locked: boolean } | null;
}
export interface RegistrationChange {
  committed: boolean; valid: boolean; planVersion: number | null; issues: string[];
  added: string[]; dropped: string[];
  /** nothing is registered yet, so saving registers every course on the card */
  registers: boolean;
  /** the registration is saved but the plan, and so the timeline, stays as it was */
  planUnchanged: boolean;
  /** what the replan changes elsewhere in the plan, in words */
  effects: string[];
}

/** The same rule failure before and after, even when its numbers differ. */
const ruleKey = (m: string) => m.replace(/\d+(\.\d+)? credits|share [\d.]+ < [\d.]+|^\d{4}-W\d+: /g, "");

/** A rule failure in plain words (the engine's messages carry rule ids and manual sections). */
function plain(m: string) {
  const course = /graduate.*\[c=([A-Z]+\d+[A-Z]?)\]/.exec(m)?.[1];
  if (course) return `${course} is needed to graduate and would be left out of your plan`;
  if (/below the \d+-credit minimum/.test(m)) return "a term would fall below the minimum credit load";
  if (/above the|maximum/i.test(m)) return "a term would go over the maximum credit load";
  if (/prerequisite/i.test(m)) return "a course would be taken before the course it requires";
  if (/goal active share/.test(m)) return "too little study time would be left for your goal";
  return "it would break a programme rule";
}

const record = (sid: string, current_courses: string[], flags: { dry_run?: boolean; student_change?: boolean; replan?: boolean }) =>
  gateway<Update>("POST", `${R(sid)}/record`, { student_id: sid, current_courses, ...flags });

/** Rule 6.1-NO-CLASH for the courses being added, each against the rest of the registration: two courses clash when
 *  every pairing of their sections has lectures that overlap in the same half of the semester. */
async function timeClashes(term: string, courses: string[], added: string[]) {
  const sections = await lectureSections(term);
  const clash = (a: string, b: string) => {
    const x = sections(a), y = sections(b);
    return x.length > 0 && y.length > 0 && x.every((s) => y.every((t) =>
      (!s.half || !t.half || s.half === t.half) && clashes(s.meetings, [{ code: b, meetings: t.meetings }]).length > 0));
  };
  return courses.flatMap((a, i) => courses.slice(i + 1)
    .filter((b) => (added.includes(a) || added.includes(b)) && clash(a, b))
    .map((b) => ({ courses: [a, b], message: `${a} and ${b} have classes at the same time.` })));
}

const termLabel = (t: string) => t.replace(/^(\d{4})-(EVEN|ODD)$/, (_, y, k) => `${k === "ODD" ? "odd" : "even"} semester ${y}`);

export async function registration(sid: string): Promise<Registration> {
  const [rec, cat, me] = await Promise.all([gateway<Record_>("GET", `${R(sid)}/record`), catalogue(), profile(sid).catch(() => null)]);
  const w = semesterWindow(rec.current_term);
  return { term: rec.current_term, semester: me?.semester || null,
    window: w && { start: w.start.toISOString(), end: w.end.toISOString(), registrationEnds: w.registrationEnds.toISOString(), state: w.state, locked: coursesLocked(w) },
    courses: rec.current.map((c) => ({ code: c.code, title: cat.courses.get(c.code)?.title ?? c.code, credits: c.credits })) };
}

/** Catalogue courses matching typed words (code or title), the ones offered this term's kind first. `have` is the
 *  semester being edited: the first matches say why they cannot be added to it. */
export async function searchCatalogue(sid: string, q: string, have: string[] = []) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return { courses: [] };
  const [rec, cat] = await Promise.all([gateway<Record_>("GET", `${R(sid)}/record`), catalogue()]);
  const kind = rec.current_term.split("-")[1];
  const taken = new Set([...rec.current.map((c) => c.code), ...rec.completed.map((c) => c.code)]);
  const hits = [...cat.courses.values()]
    .filter((c) => words.every((w) => c.code.toLowerCase().includes(w) || c.title.toLowerCase().includes(w)))
    .map((c) => ({ code: c.code, title: c.title, credits: c.credits, offeredNow: !c.offered_in.length || c.offered_in.includes(kind),
      status: rec.current.some((x) => x.code === c.code) ? "registered" : taken.has(c.code) ? "completed" : null }))
    .sort((a, b) => Number(b.offeredNow) - Number(a.offeredNow) || a.code.localeCompare(b.code));
  const registered = rec.current.map((c) => c.code);
  const draft = have.filter((c) => cat.courses.has(c)).slice(0, 12);
  const open = hits.filter((h) => h.offeredNow && h.status !== "completed" && !draft.includes(h.code)).slice(0, 12);
  const checked = await Promise.all(open.map(async (h) => {
    const courses = [...draft, h.code];
    const [r, clash] = await Promise.all([record(sid, courses, { dry_run: true, replan: false, student_change: true }),
      registered.includes(h.code) ? [] : timeClashes(rec.current_term, courses, [h.code])]);
    return { ...h, blocked: [...r.registration!.problems, ...clash].find((p) => p.courses.includes(h.code))?.message ?? null };
  }));
  return { courses: checked.sort((a, b) => Number(!!a.blocked) - Number(!!b.blocked)) };
}

/** Preview (`commit` false) or make a change to this term's registrations; committing replans the whole plan. */
export async function changeRegistration(sid: string, body: { courses?: unknown; commit?: unknown }): Promise<RegistrationChange> {
  if (!Array.isArray(body.courses) || body.courses.some((c) => typeof c !== "string" || !/^[A-Z]{2,4}\d{3}[A-Z]?$/.test(c))) {
    throw new BackendError(400, "INVALID_REQUEST", "courses must be a list of course codes.");
  }
  const courses = [...new Set(body.courses as string[])];
  if (courses.length > 12) throw new BackendError(400, "INVALID_REQUEST", "That is more courses than one term holds.");
  const [rec, cat] = await Promise.all([gateway<Record_>("GET", `${R(sid)}/record`), catalogue()]);
  const unknown = courses.filter((c) => !cat.courses.has(c));
  if (unknown.length) throw new BackendError(422, "UNKNOWN_COURSE", `${unknown.join(", ")} ${unknown.length === 1 ? "is" : "are"} not in the course catalogue.`);
  const registered = rec.current.map((c) => c.code);
  const commit = body.commit === true;
  // After the first days of the semester the courses are fixed. A student with none yet may still give them once.
  if (registered.length && coursesLocked(semesterWindow(rec.current_term))) {
    throw new BackendError(403, "COURSES_LOCKED", "Your courses for this semester are locked. Scheduling only changes the upcoming semesters.");
  }
  // Only failures this change adds can block it: what the registration already fails is not the student's change.
  const messages = (r?: Replan) => (r?.validation ?? []).map((i) => i.message ?? "").filter(Boolean);
  const [already, trial, clash] = await Promise.all([record(sid, registered, { dry_run: true }),
    record(sid, courses, { dry_run: true, student_change: true }),
    timeClashes(rec.current_term, courses, courses.filter((c) => !registered.includes(c)))]);
  const check = trial.registration!;
  const before = new Set(check.before);
  const added = courses.filter((c) => !before.has(c)), dropped = [...before].filter((c) => !courses.includes(c));
  let issues = [...check.problems, ...clash].map((p) => p.message);
  if (!issues.length) {
    const terms = trial.replan?.plan?.semester_plan.terms;
    const placed = new Set(terms?.find((t) => t.term === rec.current_term)?.courses.map((c) => c.code));
    const had = new Set(messages(already.replan).map(ruleKey));
    // The planner leaves out what it cannot place, without failing a rule: that is a refusal too.
    if (terms && !terms.length) issues = ["No workable plan can be built with these courses."];
    else if (terms) issues = added.filter((c) => !placed.has(c)).map((c) => `${c} cannot be placed in this semester.`);
    if (!issues.length) issues = messages(trial.replan).filter((m) => !had.has(ruleKey(m))).map(plain);
  }
  const valid = !issues.length;
  const out = commit && valid ? await record(sid, courses, { student_change: true }) : trial;
  const rp = out.replan;
  // The planner keeps the old plan when any rule still fails; the registration itself is saved.
  const keepsPlan = valid && rp?.validation_ok === false;
  const name = (code: string) => `${code} ${cat.courses.get(code)?.title ?? ""}`.trim();
  const d = rp?.diff;
  const effects = d ? [
    ...d.courses_added.filter((c) => !courses.includes(c.code)).map((c) => `${name(c.code)} added to the ${termLabel(c.term)}`),
    ...d.courses_removed.filter((c) => !before.has(c.code)).map((c) => `${name(c.code)} taken out of the ${termLabel(c.term)}`),
    ...d.courses_moved.map((c) => `${name(c.code)} moves from the ${termLabel(c.from_term)} to the ${termLabel(c.to_term)}`),
  ] : [];
  return {
    committed: commit && valid, valid,
    planVersion: keepsPlan ? (await currentPlan(sid))?.version ?? null : rp?.plan_version ?? null,
    issues: [...new Set(issues)].slice(0, 5),
    added, dropped, registers: !registered.length, planUnchanged: keepsPlan,
    effects: valid ? [...check.warnings, ...(keepsPlan
      ? [`Your courses will be saved, but your later semesters and timeline will not change: the planner cannot rebuild a plan that passes every programme rule.${dropped.length ? " Until it can, a dropped course may not appear in any later semester." : ""}`]
      : effects)] : [],
  };
}
