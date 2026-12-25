/** The orchestrator's onboarding step (onboarding/models.py), as the screens use it. */
export interface OnboardingOption {
  value: string;
  label: string;
  detail?: Record<string, unknown>;
  preselected?: boolean;
}

export interface OnboardingQuestion {
  id: string;
  step: string;
  kind: "single" | "multi" | "text" | "number" | "scale" | "upload" | "confirm";
  prompt: string;
  options: OnboardingOption[];
  allow_other: boolean;
  allow_none: boolean;
  allow_not_sure: boolean;
  allow_skip: boolean;
  max_select: number | null;
  context: Record<string, unknown>;
}

export interface OnboardingView {
  session_id: string;
  step: string;
  done: boolean;
  question: OnboardingQuestion | null;
  notice: string | null;
  progress: { student_id?: string; step_index?: number };
}

export type SemesterKey = "spi" | "credits" | "courses" | "backlogs";

export interface CourseRow {
  code: string;
  grade: string | null;
  credits: number | null;
}

/** What a grade sheet gave for the academic details form. A value the sheet could not give is "". */
export interface GradesheetRead {
  course: string;
  batch: string;
  cgpa: string;
  /** The current semester, 0 when the sheet does not say. */
  semester: number;
  sems: Record<number, Record<SemesterKey, string> & { term: string; rows: CourseRow[]; calculated: boolean }>;
  /** True when the grade scale reproduces the CPI printed on the sheet, so SPIs may be calculated with it. */
  scaleFits: boolean;
}

/** What the dashboard's upload read, and which courses it added to the record. */
export interface SheetResult {
  saved: number;
  skipped: number;
  unknown: string[];
  cgpa: string;
  sems: { n: number; spi: string; calculated: boolean; rows: (CourseRow & { added: boolean })[] }[];
}
