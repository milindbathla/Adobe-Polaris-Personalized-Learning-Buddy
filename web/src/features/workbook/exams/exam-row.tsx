import Link from "next/link";
import { buttonClass } from "@/components/ui/button";
import { CountUp } from "@/components/ui/count-up";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import { daysFromNow, MONTHS, WEEKDAYS } from "../shared/format";
import type { Tint } from "../shared/ui";
import type { ExamDetail } from "../types";
import { isWeak } from "./topics";

/** Dashed track in the course's light shade, as the boards draw topics that need work. */
const dashed = (mid: string) => ({ background: `repeating-linear-gradient(90deg,${mid} 0 2px,#fff 2px 5px)` });

/** Readiness as a 44px ring, its track dashed. */
function ReadyRing({ value, tint }: { value: number; tint: Tint }) {
  const c = 2 * Math.PI * 18;
  return (
    <span className="relative grid size-11 shrink-0 place-items-center">
      <svg width="44" height="44" viewBox="0 0 44 44" aria-hidden className="absolute inset-0">
        <circle cx="22" cy="22" r="18" fill="none" style={{ stroke: tint.mid }} strokeWidth="5" strokeDasharray="1.2 2.4" />
        <circle cx="22" cy="22" r="18" fill="none" style={{ stroke: tint.ink }} strokeWidth="5" strokeLinecap="round" strokeDasharray={`${(c * value) / 100} ${c - (c * value) / 100}`} transform="rotate(-90 22 22)" />
      </svg>
      <span className="relative text-[12px] font-extrabold text-ink"><CountUp value={value} suffix="%" /></span>
    </span>
  );
}

/** Clicking the row opens the plan (the hidden button is its keyboard control); "Practise" goes to the quiz. */
export function ExamRow({ exam, next, selected, picked, tint, onClick }: {
  exam: ExamDetail;
  next: boolean;
  selected: boolean;
  picked: boolean;
  tint: Tint;
  onClick: () => void;
}) {
  const at = new Date(exam.at);
  const days = daysFromNow(exam.at);
  const weak = exam.topics.filter(isWeak);
  return (
    <div id={`exam-${exam.id}`} onClick={onClick}
      className={cn("flex w-full cursor-pointer items-center gap-5 rounded-[14px] bg-surface py-3 pr-4 pl-3 text-left",
        picked || selected ? "border-2 border-ink shadow-[0_6px_18px_rgba(0,0,0,0.06)]" : "border border-[#e6e6e6] hover:border-line-strong")}>
      <span className={cn("flex w-16 shrink-0 flex-col items-center justify-center rounded-xl py-2", !next && "bg-fill text-ink")}
        style={next ? { background: tint.soft, color: tint.ink } : undefined}>
        <span className="text-[12px] font-bold uppercase opacity-70">{WEEKDAYS[at.getDay()]}</span>
        <b className="text-[26px] leading-[1.05]">{at.getDate()}</b>
        <span className="text-[12px] opacity-70">{MONTHS[at.getMonth()]}</span>
      </span>
      <span className="flex w-[170px] shrink-0 flex-col gap-0.5 xl:w-[220px]">
        <span className="text-xs text-muted">{exam.courseCode !== "TERM" && `${exam.courseCode} · `}in {days} {days === 1 ? "day" : "days"}</span>
        <b className="line-clamp-2 text-[17px] wrap-anywhere" title={exam.name}>{exam.name}</b>
        <span className="truncate text-[13px] text-muted">{exam.courseName}</span>
      </span>
      <span className="flex w-[150px] shrink-0 items-center gap-2.5 border-l border-fill pl-4">
        <ReadyRing value={exam.readiness} tint={tint} />
        <span className="flex flex-col text-xs leading-[1.3] text-sub">
          <b className="text-[13px] text-ink">{weak.length} weak</b>of {exam.topics.length} topics
        </span>
      </span>
      <span className="flex min-w-0 flex-1 items-center gap-5 border-l border-fill pl-4">
        <span className="flex min-w-0 flex-1 flex-col gap-2">
          <span className="flex gap-1">
            {[...exam.topics].sort((a, b) => b.strength - a.strength).map((t, i) => (
              <span key={t.name} title={isWeak(t) ? `${t.name} · needs work` : t.name} className="grow-x h-2.5 flex-1 rounded-[5px]"
                style={{ ...(isWeak(t) ? dashed(tint.mid) : { background: tint.line }), "--d": `${i * 40}ms` } as React.CSSProperties} />
            ))}
          </span>
          <span className="truncate text-[13px] text-sub"><b className="text-ink">Needs work:</b> {weak.length ? weak.map((t) => t.name).join(", ") : "none"}</span>
        </span>
        {exam.quizId && (
          <Link href={ROUTES.quiz(exam.quizId)} onClick={(e) => e.stopPropagation()} className={buttonClass({ variant: "secondary", size: "sm" })}>
            Practise
          </Link>
        )}
      </span>
      <button type="button" aria-expanded={selected} aria-label={`Open plan for ${exam.courseCode !== "TERM" ? `${exam.courseCode} ` : ""}${exam.name}`}
        className="sr-only focus-visible:not-sr-only focus-visible:grid focus-visible:size-8 focus-visible:shrink-0 focus-visible:place-items-center focus-visible:rounded-full">
        ›
      </button>
    </div>
  );
}
