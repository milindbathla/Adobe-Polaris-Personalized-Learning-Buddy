import type { Assignment } from "@/types/core";
import type { Quiz } from "@/features/workbook/types";

export interface CourseTopic {
  name: string;
  status: "done" | "inProgress" | "notStarted";
}

export interface CourseDetail {
  code: string;
  name: string;
  semester: number;
  /** One line such as "In progress · next: Inner products". */
  state: string;
  progress: number;
  topics: CourseTopic[];
  resources: { title: string; meta: string }[];
  assignments: Assignment[];
  quizzes: Quiz[];
}
