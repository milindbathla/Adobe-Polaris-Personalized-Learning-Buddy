import { CalendarDays, Play, RotateCcw } from "lucide-react";
import Link from "next/link";
import { buttonClass } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import type { Quiz } from "../types";
import { ModeChip } from "./mode-chip";

/** The adapter's wording for a quiz whose questions are not written yet; said once in the section note instead. */
const GENERIC = "Questions written when you open it";

/**
 * Upcoming (to take) or past (taken) quizzes as cards. Every quiz the adapter builds is multiple choice, so the mode
 * is always multiple choice. `groups` with a label get their own heading row (past quizzes by week).
 */
export function QuizList({ caption, groups, openId, nowId, inkOf, onToggle }: {
  caption: string;
  groups: { key: string; label?: string; range?: string; quizzes: Quiz[] }[];
  openId: string | null;
  /** The soonest quiz, which gets the one accent button. */
  nowId?: string;
  /** Text colour of a course code. */
  inkOf: (courseCode: string) => string;
  onToggle: (id: string) => void;
}) {
  return (
    <div role="group" aria-label={caption}>
      {groups.map((g) => (
        <div key={g.key}>
          {g.label && (
            <div className="mt-1 flex items-baseline gap-2 border-t border-[#ededed] px-1.5 pt-3.5 pb-1.5">
              <b className="text-[13px] text-ink">{g.label}</b>
              <span className="text-xs text-muted">{g.range}</span>
              <span className="ml-auto text-xs text-muted">{g.quizzes.length} {g.quizzes.length === 1 ? "quiz" : "quizzes"}</span>
            </div>
          )}
          {g.quizzes.map((q) => q.status === "todo" ? (
            <div key={q.id} className={cn("mt-2.5 flex flex-col gap-2 rounded-2xl border bg-surface px-[18px] py-4 hover:border-line-strong hover:bg-[#fafafa]",
              q.id === openId ? "border-ink" : "border-[#e6e6e6]")}>
              <span className="flex items-center gap-2">
                <b className="text-[13px] font-extrabold" style={{ color: inkOf(q.courseCode) }}>{q.courseCode === "SKILLS" ? "Skills" : q.courseCode}</b>
                <Chip>{q.kind === "quiz" ? "Practice quiz" : "Graded quiz"}</Chip>
                {q.availability === "Ready now" && <Chip tone="positive">Open now</Chip>}
              </span>
              <button type="button" onClick={() => onToggle(q.id)} aria-expanded={q.id === openId} data-no-motion
                className="rounded-lg text-left hover:underline">
                <b className="text-lg leading-[1.3] font-extrabold text-ink">{q.topic}</b>
              </button>
              <span className="flex items-center gap-2">
                <span className="min-w-0 text-[13px] text-muted">
                  {[q.availability !== GENERIC && q.availability, `${q.questionCount} ${q.questionCount === 1 ? "question" : "questions"}`, `${q.minutes} min`, q.level].filter(Boolean).join(" · ")}
                </span>
                <Link href={ROUTES.quiz(q.id)} data-no-motion
                  className={buttonClass({ variant: q.id === nowId ? "accent" : "secondary", size: "sm", className: "ml-auto" })}>
                  <Play aria-hidden className="size-3.5" />Take quiz now
                </Link>
              </span>
            </div>
          ) : (
            <div key={q.id} className={cn("mt-2.5 flex flex-col rounded-2xl border bg-surface px-[18px] py-4 hover:border-line-strong hover:bg-[#fafafa]",
              q.id === openId ? "border-ink" : "border-[#e6e6e6]")}>
              <span className="flex items-center gap-2">
                <b className="text-[15px] font-extrabold" style={{ color: inkOf(q.courseCode) }}>{q.courseCode === "SKILLS" ? "Skills" : q.courseCode}</b>
                <span className="ml-auto flex items-center gap-1.5 text-[13px] whitespace-nowrap text-sub">
                  <CalendarDays aria-hidden className="size-3.5" />{q.takenAt}
                </span>
              </span>
              <button type="button" onClick={() => onToggle(q.id)} aria-expanded={q.id === openId} data-no-motion
                className="mt-2.5 grid rounded-lg text-left hover:underline">
                <b className="text-base leading-[1.3] text-ink">{q.number}</b>
                <span className="text-[13px] text-muted">{q.topic}</span>
              </button>
              <span className="mt-3.5 flex items-center gap-2">
                <ModeChip mode="objective" />
                <span className="ml-auto text-sm text-muted tabular-nums"><b className="text-lg text-ink">{q.score}</b>/10</span>
                <Link href={`${ROUTES.quiz(q.id)}?retake=1`} data-no-motion className={buttonClass({ variant: "secondary", size: "sm" })}
                  // the quiz page keeps a finished result for this tab; a retake starts over
                  onClick={() => sessionStorage.removeItem(`quiz:${q.id}`)}>
                  <RotateCcw aria-hidden className="size-3.5" />Retake quiz
                </Link>
              </span>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}
