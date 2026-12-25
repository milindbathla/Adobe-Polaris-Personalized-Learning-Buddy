import Link from "next/link";
import { ArrowLeft, ListChecks, Timer } from "lucide-react";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import { clock } from "./use-countdown";

interface Props {
  title: string;
  subtitle: string;
  secondsLeft: number;
  total: number;
  current: number;
  answers: Record<number, unknown>;
  flags: number[];
  onJump: (index: number) => void;
  onSubmit: () => void;
}

export function QuizHeader({ title, subtitle, secondsLeft, total, current, answers, flags, onJump, onSubmit }: Props) {
  return (
    <header className="flex flex-none flex-wrap items-center gap-x-5 gap-y-3 border-b border-[#ededed] px-4 py-[18px] sm:px-6">
      <Link href={`${ROUTES.workbook}?tab=quizzes`} className="flex h-11 items-center gap-1.5 rounded-full border-[1.5px] border-line-strong pr-4 pl-3 text-sm font-bold text-ink hover:bg-fill">
        <ArrowLeft size={16} aria-hidden />Exit
      </Link>
      <div className="mr-auto flex min-w-0 flex-1 basis-52 flex-col gap-0.5">
        <span className="text-[13px] font-bold text-violet-ink">{subtitle}</span>
        <div className="flex flex-wrap items-center gap-3">
          <h1 title={title} className="truncate text-2xl leading-tight font-extrabold text-ink">{title}</h1>
          {/* Every question the engine serves to this screen is multiple choice. */}
          <span className="flex h-7 items-center gap-1.5 rounded-full bg-blue-soft pr-3 pl-2.5 text-[13px] font-bold text-[#245c9e]">
            <ListChecks size={14} aria-hidden />Multiple choice
          </span>
        </div>
      </div>
      <nav aria-label="Question list" className="flex items-center gap-3">
        <span aria-live="polite" className="text-[13px] font-bold whitespace-nowrap text-ink">Question {current + 1} of {total}</span>
        <ol className="flex gap-1">
          {Array.from({ length: total }, (_, i) => {
            const here = i === current;
            const done = answers[i] !== undefined;
            const flagged = flags.includes(i);
            const label = `Question ${i + 1}, ${done ? "answered" : "not answered"}${flagged ? ", flagged" : ""}`;
            return (
              <li key={i}>
                <button type="button" onClick={() => onJump(i)} aria-current={here ? "step" : undefined} aria-label={label} title={label}
                  className="grid h-8 w-6 place-items-center rounded-md hover:bg-fill">
                  <span aria-hidden className={cn("w-full rounded-full", here ? "h-3.5 border-2 border-ink" : "h-2",
                    // A flag is a dashed outline, so it reads without colour; the fill still says answered or not.
                    flagged && !here ? cn("border-[1.5px] border-dashed border-ink", done ? "bg-faint" : "bg-surface") : done ? "bg-text" : "bg-line")} />
                </button>
              </li>
            );
          })}
        </ol>
      </nav>
      <div role="timer" className={cn("flex h-11 items-center gap-2 rounded-full px-4 text-lg font-extrabold tabular-nums",
        secondsLeft <= 60 ? "bg-[#fff5f3] text-red" : "bg-fill text-ink")}>
        <Timer size={18} aria-hidden />
        <span>{clock(secondsLeft)}</span>
        <span className="sr-only">left</span>
      </div>
      <span role="status" className="sr-only">{secondsLeft <= 60 && "Less than one minute left."}</span>
      <button type="button" onClick={onSubmit} className="h-11 rounded-full bg-text px-5 text-[15px] font-bold text-white hover:bg-ink">End quiz</button>
    </header>
  );
}
