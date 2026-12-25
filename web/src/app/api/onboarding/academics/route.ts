import { GRADES } from "@/features/onboarding/academics/grades";
import { pastTerm, startOnboarding } from "@/server/accounts/onboarding";
import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";

const CODE = /^[A-Z]{2,4}\d{3}[A-Z]?$/;
const TERM = /^(\d{4}-(ODD|EVEN|SUMMER)|SEM\d{1,2})$/;

/** One corrected or removed course as the line the grade sheet confirmation reads. Checked strictly: it is parsed as text. */
function line(row: unknown) {
  const r = (row ?? {}) as { code?: unknown; term?: unknown; grade?: unknown; credits?: unknown; remove?: unknown };
  const code = str(r.code, "course code", 10);
  const term = str(r.term, "term", 12);
  const grade = r.grade == null ? "" : String(r.grade);
  const credits = r.credits == null ? null : Number(r.credits);
  if (!CODE.test(code) || !TERM.test(term) || (grade && !GRADES.includes(grade)) ||
    (credits != null && !(credits > 0 && credits <= 30))) {
    throw new BackendError(422, "INVALID_ARGUMENTS", `Check the course ${code}.`);
  }
  if (r.remove === true) return `REMOVE ${code} ${term}`;
  return [code, term, credits == null ? "" : String(Math.round(credits * 10) / 10), grade].filter(Boolean).join(" ");
}

/**
 * Body: course, semester, cpi, sheet (true when a read grade sheet is attached), corrected or removed course rows, and
 * without a sheet `courses`: every past course typed, as {semester, code, grade, credits}.
 *
 * The course history is required past the first semester: the goal questions and the plan read it from the record and
 * never ask for courses one at a time, so a student does not get past this screen without it.
 */
export async function POST(request: Request) {
  return handle(async () => {
    const body = await readBody(request);
    const course = str(body.course, "course", 120);
    const semester = Number(body.semester);
    if (!Number.isInteger(semester) || semester < 1 || semester > 10) throw new BackendError(422, "INVALID_ARGUMENTS", "Pick your current semester.");
    const cpiNum = Number(body.cpi);
    const cpi = body.cpi && Number.isFinite(cpiNum) && cpiNum >= 0 && cpiNum <= 10 ? String(cpiNum) : undefined;
    const sheet = body.sheet === true;
    const rows = Array.isArray(body.corrections) ? body.corrections.slice(0, 120) : [];
    const typed = (Array.isArray(body.courses) ? body.courses.slice(0, 120) : []) as { semester?: unknown }[];
    const courses = sheet ? [] : typed.map((r) => {
      const n = Number(r.semester);
      if (!Number.isInteger(n) || n < 1 || n >= semester) throw new BackendError(422, "INVALID_ARGUMENTS", "A course is in a semester that has not happened yet.");
      return { n, line: line({ ...r, term: pastTerm(n, semester) }) };
    });
    if (!sheet) {
      const empty = Array.from({ length: semester - 1 }, (_, i) => i + 1).filter((n) => !courses.some((c) => c.n === n));
      if (empty.length) {
        throw new BackendError(422, "COURSES_NEEDED",
          `Add your courses for semester ${empty.join(", ").replace(/, (\d+)$/, " and $1")}, or upload your grade sheet.`);
      }
    }
    return startOnboarding({ course, semester, cpi, sheet, corrections: rows.map(line), courses: courses.map((c) => c.line) });
  });
}
