/** Course projection (R06 / COURSE-001): catalogue + assessment-KB syllabus + plan placement. */
import type { CourseDetail } from "@/features/course/types";
import { catalogue } from "../catalogue";
import { BackendError, gateway } from "../client";
import { practiceCourses } from "../practice";
import { currentPlan, semesterNumber } from "../profile";
import { quizzes } from "../quizbook";
import { cleanTopics } from "../topics";
import { assignmentsData } from "./assignments";

interface CourseRecord {
  course_code: string; title: string; skills: string[]; skill_names: string[]; credits: string;
  prerequisite: string; topics: string[]; origin: string;
}

/** COURSE-001 in the original CourseDetail shape. No service tracks topic completion or course progress, so topics
 *  are "not started" and progress is 0; assignments are the student's own for this course; quizzes are this course's practice quiz and the
 *  quizzes taken on its skill. */
export async function course(studentId: string, code: string): Promise<CourseDetail> {
  const clean = code.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 16);
  const [cat, record, plan, me] = await Promise.all([
    catalogue(),
    gateway<CourseRecord>("GET", `/assessment/courses/${encodeURIComponent(clean)}`).catch((e) => {
      if (e instanceof BackendError && e.status === 404) return null;
      throw e;
    }),
    currentPlan(studentId).catch(() => null),
    gateway<{ summary: { year_of_study: number | null } }>("GET", `/assessment/students/${encodeURIComponent(studentId)}`).catch(() => null),
  ]);
  const entry = cat.courses.get(clean);
  const terms = plan?.plan.semester_plan.terms ?? [];
  const at = terms.findIndex((t) => t.courses.some((c) => c.code === clean));
  const placed = at >= 0 ? terms[at].courses.find((c) => c.code === clean)! : null;
  // A course the plan references must open even when the catalogue lacks it (a KB gap, reported, not hidden).
  if (!entry && !record && !placed) throw new BackendError(404, "UNKNOWN_COURSE", `No course ${clean} in the catalogue.`);
  const firstSem = semesterNumber(me?.summary.year_of_study ?? null, terms[0]?.term ?? null) ?? 0;
  const topics = cleanTopics(record?.topics ?? []);
  const book = await quizzes(studentId).catch(() => null);
  const work = await assignmentsData(studentId).catch(() => null);
  // registered courses can be missing from the plan (a registration the planner did not commit)
  const registered = !placed && (await practiceCourses(studentId)).includes(clean);
  return {
    code: clean,
    name: entry?.title ?? record?.title ?? clean,
    semester: placed ? firstSem + at : 0,
    state: placed ? `${placed.slot} · ${placed.credits} credits · ${placed.why}` : registered ? "Registered this semester" : "Not in your current plan",
    progress: 0,
    topics: topics.map((name) => ({ name, status: "notStarted" as const })),
    resources: record ? [{ title: "Course syllabus", meta: `${topics.length} topics` }] : [],
    assignments: work?.assignments.filter((a) => a.courseCode === clean) ?? [],
    quizzes: book?.quizzes.filter((q) => q.courseCode === clean) ?? [],
  };
}
