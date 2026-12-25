export interface QuizQuestion {
  kind: "Concept" | "Calculation" | "Proof" | "Coding";
  /** How it is answered: pick an option, type a number, or write a Python function (run in the local sandbox). */
  format: "mcq" | "numeric" | "code";
  text: string;
  options: string[];
  hint: string;
  /** numeric: the unit the answer is in. */
  unit?: string;
  /** code: the function to write, as a starting point (Python). */
  starter?: string;
  /** code: the starting point per language the question can be answered in (Python always; C, C++, R when its
   *  tests take simple values). */
  starters?: Partial<Record<CodeLanguage, string>>;
  /** code: the visible sample tests (the call's arguments and the expected return value); more tests stay hidden. */
  samples?: { input: string; expected: string }[];
}

/** An option index (mcq) or the typed answer (numeric, code). */
export type QuizAnswer = number | string;

export interface QuizAttempt {
  id: string;
  title: string;
  difficulty: string;
  secondsLeft: number;
  /** Progress saved so far: question index to option index, plus flagged indexes. */
  current: number;
  answers: Record<number, QuizAnswer>;
  flags: number[];
  questions: QuizQuestion[];
}

export interface QuizResult {
  total: number;
  answered: number;
  flagged: number;
  hintsUsed: number;
  /** 0-100 over the answered questions, once graded. */
  score?: number;
  /** code questions: unit tests passed per answered question. */
  codeResults?: { question: number; passed: number; total: number; error?: string }[];
  /** Every answered question: right or wrong, what was given, the right answer and why. */
  questions?: { n: number; text: string; format: "mcq" | "numeric" | "code"; correct: boolean; score: number;
    given: string; answer: string | null; explanation: string; misconception: string | null }[];
  /** How each skill the quiz tested moved: mastery estimate (0-100) before and after. */
  skills?: { id: string; name: string; before: number; after: number }[];
}

export const CODE_LANGUAGES = ["python", "c", "cpp", "r"] as const;
export type CodeLanguage = (typeof CODE_LANGUAGES)[number];
export const LANGUAGE_LABEL: Record<CodeLanguage, string> = { python: "Python", c: "C", cpp: "C++", r: "R" };

/** The student's code run against a question's visible sample tests. */
export interface SampleRun {
  passed: number;
  total: number;
  hidden: number;
  /** set when the program did not compile or run */
  error?: string | null;
  results: { input: string; expected: string; output: string; passed: boolean }[];
}
