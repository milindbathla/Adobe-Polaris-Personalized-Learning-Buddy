import type { CourseRow } from "@/types/onboarding";

/*
 * Points per grade on a 10-point scale. The repository has no such table (config/thresholds.yaml only maps grades to
 * 0-100 scores), so this is an assumption: SPIs are calculated with it only when it reproduces the sheet's own CPI.
 * No browser imports here: the server reads this file too.
 */
export const GRADE_POINTS: Record<string, number> = { "A*": 10, A: 10, "B+": 9, B: 8, "C+": 7, C: 6, "D+": 5, D: 4, E: 2, F: 0 };

/** Every grade a course row may be set to. S is a pass that does not count towards the average. */
export const GRADES = [...Object.keys(GRADE_POINTS), "S"];

export function average(rows: CourseRow[]) {
  const graded = rows.filter((r) => r.grade != null && r.grade in GRADE_POINTS && r.credits);
  const credits = graded.reduce((n, r) => n + r.credits!, 0);
  return credits ? graded.reduce((n, r) => n + GRADE_POINTS[r.grade!] * r.credits!, 0) / credits : null;
}

export function matchesCpi(rows: CourseRow[], cpi: number | null) {
  const got = average(rows);
  return cpi != null && got != null && Math.abs(cpi - got) < 0.015;
}

/** Credits, course count and backlogs of one semester, from its course rows. */
export function semesterCounts(rows: CourseRow[]) {
  const backlogs = rows.filter((r) => r.grade === "F").length;
  const passed = rows.filter((r) => r.grade !== "F");
  return {
    // left blank rather than under-reported when a course has no credits
    credits: passed.every((r) => r.credits != null) ? String(passed.reduce((sum, r) => sum + r.credits!, 0)) : "",
    courses: String(rows.length),
    backlogs: backlogs === 0 ? "None" : backlogs > 2 ? "3 or more" : String(backlogs),
  };
}
