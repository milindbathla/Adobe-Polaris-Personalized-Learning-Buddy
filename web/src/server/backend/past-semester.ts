/** Saves what a student remembers about a semester with nothing on record. A course with a grade or a semester on
 *  record is never changed. One listed with neither (onboarding assumes it was passed) gets them filled in. */
import { GRADES } from "@/features/onboarding/academics/grades";
import type { GradesheetRead, SheetResult } from "@/types/onboarding";
import { BackendError, gateway } from "./client";
import { semesterPlan, termOf, type AcademicRecord } from "./projections/semesters";

const refuse = (message: string) => new BackendError(422, "INVALID_ARGUMENTS", message);
/** Passing grades only: a failed course is a backlog, which this form does not record. */
const PASSING = GRADES.filter((g) => g !== "F");
/** CHE211 and CHE211M are one course here (D115). */
const stem = (code: string) => code.replace(/(\d)[A-Z]$/, "$1");

export async function addPastSemester(sid: string, body: { semester?: unknown; courses?: unknown }) {
  const plan = await semesterPlan(sid);
  const here = plan?.semesters.find((s) => s.state === "now");
  const n = Number(body.semester);
  if (!plan || !here || !plan.missing.includes(n)) throw refuse("That semester is already on record.");

  const rows = Array.isArray(body.courses) ? body.courses.slice(0, 15) : [];
  if (!rows.length) throw refuse("Add at least one course.");
  const R = `/recommendation/students/${encodeURIComponent(sid)}`;
  const record = await gateway<AcademicRecord>("GET", `${R}/record`);
  const taken = new Set([...record.completed.filter((c) => c.grade || c.term), ...record.current].map((c) => stem(c.code)));
  const term = termOf(plan.currentTerm, here.number, n);
  const completed = rows.map((row) => {
    const { code: raw, grade } = (row ?? {}) as { code?: unknown; grade?: unknown };
    const code = String(raw ?? "").toUpperCase().replace(/[\s-]/g, "").slice(0, 12);
    if (!code) throw refuse("Every row needs a course code.");
    if (typeof grade !== "string" || !PASSING.includes(grade)) throw refuse(`Choose a grade for ${code}.`);
    if (taken.has(stem(code))) throw refuse(`${code} is already on your record or listed twice.`);
    taken.add(stem(code));
    return { code, grade, term, evidence_strength: "self_declared" };
  });
  await gateway("POST", `${R}/record`, { student_id: sid, completed }, { timeoutMs: 120_000 });
  return { saved: completed.length };
}

/**
 * Saves a scanned grade sheet straight to the record: passed courses of semesters before the current one. A course
 * that already has a grade is left alone, and codes the knowledge base lacks are reported, not saved.
 */
export async function addSheet(sid: string, sheet: GradesheetRead): Promise<SheetResult> {
  const plan = await semesterPlan(sid);
  const R = `/recommendation/students/${encodeURIComponent(sid)}`;
  const record = await gateway<AcademicRecord>("GET", `${R}/record`);
  const here = plan?.semesters.find((s) => s.state === "now")?.number ?? sheet.semester;
  const currentTerm = plan?.currentTerm ?? (record as AcademicRecord & { current_term?: string }).current_term;
  if (!here || !currentTerm) throw refuse("Your current semester isn’t known yet.");
  const taken = new Set([...record.completed.filter((c) => c.grade), ...record.current].map((c) => stem(c.code)));
  const rows = Object.entries(sheet.sems).filter(([n]) => Number(n) < here).flatMap(([n, sem]) => sem.rows.map((r) => ({ ...r, n: Number(n) })));
  let completed = rows.flatMap((r) => {
    if (!r.grade || !PASSING.includes(r.grade) || taken.has(stem(r.code))) return [];
    taken.add(stem(r.code));
    return [{ code: r.code, grade: r.grade, term: termOf(currentTerm, here, r.n), evidence_strength: "self_declared" }];
  });
  const cpi = Number(sheet.cgpa) > 0 ? Number(sheet.cgpa) : undefined;
  const send = () => gateway("POST", `${R}/record`, { student_id: sid, completed, cpi }, { timeoutMs: 120_000 });
  let unknown: string[] = [];
  if (completed.length || cpi !== undefined) {
    try {
      await send();
    } catch (e) {
      // the planner refuses the whole batch for one unknown code and names them
      if (!(e instanceof BackendError) || !e.message.includes("unknown course codes")) throw e;
      unknown = completed.map((c) => c.code).filter((code) => e.message.includes(`'${code}'`));
      completed = completed.filter((c) => !unknown.includes(c.code));
      if (completed.length || cpi !== undefined) await send();
    }
  }
  const added = new Set(completed.map((c) => c.code));
  const sems = Object.entries(sheet.sems).map(([n, sem]) => ({
    n: Number(n), spi: sem.spi, calculated: sem.calculated,
    rows: sem.rows.map((r) => ({ code: r.code, grade: r.grade, credits: r.credits, added: added.has(r.code) })),
  })).sort((a, b) => a.n - b.n);
  return { saved: completed.length, skipped: rows.length - completed.length, unknown, cgpa: sheet.cgpa, sems };
}
