import { BuddyMark } from "@/components/ui/buddy-mark";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { TickRing } from "@/components/ui/progress";
import { CountUp } from "@/components/ui/count-up";
import { cn } from "@/lib/cn";
import { askBuddy } from "@/lib/buddy";
import { ASSISTANT_NAME, ROUTES } from "@/lib/constants";
import { clock, dayDate, daysFromNow, planWhen } from "../shared/format";
import type { Tint } from "../shared/ui";
import type { ExamDetail } from "../types";
import { isWeak } from "./topics";

const ORANGE = { line: "#f2a35c", mid: "var(--tint-f2a35c-mid, #f9d6b5)", ink: "var(--color-orange-ink)" };
/** Dashed track with a solid fill, as the boards draw mastery. */
const track = (mid: string) => ({ background: `repeating-linear-gradient(90deg,${mid} 0 2px,#fff 2px 5px)` });

/** The readiness dial in the course's colour. */
function Gauge({ value, tint }: { value: number; tint: Tint }) {
  const filled = Math.round((48 * value) / 100);
  return (
    <div role="img" aria-label={`${value}% ready`} className="w-full">
      <TickRing className="w-[220px]" tick={(i) => i < filled
        ? { className: "fade-in", style: { stroke: tint.line, animationDelay: `${i * 18}ms` } }
        : { style: { stroke: tint.soft } }}>
        <b className="block text-[40px] leading-none font-extrabold tracking-[-0.02em] text-ink"><CountUp value={value} suffix="%" /></b>
        <span className="mt-1 block text-[13px] text-muted">ready</span>
      </TickRing>
    </div>
  );
}

const CARD = "flex min-w-0 flex-col rounded-2xl border border-[#e6e6e6] bg-surface px-[22px] py-5";

/** Two cards for the next exam: its readiness and date, then topic mastery with Buddy's plan. */
export function NextExam({ exam, tint, isNext }: { exam: ExamDetail; tint: Tint; isNext: boolean }) {
  const days = daysFromNow(exam.at);
  const topics = [...exam.topics].sort((a, b) => b.strength - a.strength);
  const weak = exam.topics.filter(isWeak).length;
  return (
    <>
      <section className={cn(CARD, "gap-4")}>
        <div className="flex flex-col gap-1">
          <span className="text-[13px] font-extrabold" style={{ color: tint.ink }}>{isNext ? "Next exam" : "Selected exam"} · {exam.courseCode !== "TERM" && `${exam.courseCode} · `}{exam.courseName}</span>
          <b className="text-2xl leading-[1.15] wrap-anywhere text-ink">{exam.name}</b>
          <span className="text-[13px] text-muted">
            {[exam.duration, exam.marks === null ? null : `${exam.marks} marks`, exam.syllabus].filter(Boolean).join(" · ")}
          </span>
        </div>
        <div className="flex min-h-[170px] flex-1 items-center justify-center">
          <Gauge value={exam.readiness} tint={tint} />
        </div>
        <div className="flex items-center gap-3.5 rounded-[14px] px-3.5 py-3" style={{ background: tint.soft }}>
          <span className="flex items-baseline gap-1">
            <b className="text-[32px] leading-none tracking-[-0.02em] text-ink">{days}</b>
            <span className="text-[13px] text-sub">{days === 1 ? "day" : "days"}</span>
          </span>
          <span className="w-px self-stretch bg-ink/10" />
          <span className="flex flex-col gap-px text-[13px] text-sub">
            <b className="text-sm text-ink">{dayDate(exam.at)}</b>
            <span>{clock(exam.at)} · Room {exam.room}</span>
          </span>
        </div>
        <div className="flex gap-2">
          {exam.quizId && <Link href={ROUTES.quiz(exam.quizId)} className="flex h-10 flex-1 items-center justify-center gap-2 rounded-full bg-accent px-[18px] text-sm font-bold text-white hover:bg-[#2c4bd9]">Start exam quiz</Link>}
          <Button variant="secondary" className="border! pr-4! pl-3!"
            onClick={() => askBuddy({ text: `Help me prepare for ${exam.name}.`, screen: "CALENDAR", selectedRef: exam.courseCode })}>
            <BuddyMark aria-hidden className="size-4" />Ask {ASSISTANT_NAME}
          </Button>
        </div>
      </section>
      <section className={cn(CARD, "gap-[18px]")}>
        <div className="flex flex-1 flex-col gap-3.5">
          <span className="flex items-baseline gap-2">
            <b className="text-base font-extrabold text-ink">Topic mastery</b>
            <span className="text-xs text-muted">({weak} need work)</span>
          </span>
          {topics.map((t, i) => {
            const bad = isWeak(t);
            const c = bad ? ORANGE : { line: tint.line, mid: tint.mid, ink: "var(--color-sub)" };
            return (
              <Link key={t.name} href={exam.quizId ? ROUTES.quiz(exam.quizId) : `${ROUTES.workbook}?tab=practice`} aria-label={`Practise ${t.name}, strength ${t.strength} of 5`}
                className="grid grid-cols-[120px_minmax(0,1fr)_40px] items-center gap-3.5 hover:underline">
                <span className={cn("truncate text-sm", bad ? "font-bold text-ink" : "text-sub")}>{t.name}</span>
                <span className="flex h-3 overflow-hidden rounded-md" style={track(c.mid)}>
                  <span className="grow-x rounded-md" style={{ width: `${t.strength * 20}%`, background: c.line, "--d": `${i * 80}ms` } as React.CSSProperties} />
                </span>
                <span className="text-right text-[13px] font-bold" style={{ color: c.ink }}><CountUp value={t.strength * 20} suffix="%" /></span>
              </Link>
            );
          })}
        </div>
        <div className="mt-auto flex flex-col gap-3.5 border-t border-fill pt-4">
          <span className="flex items-center gap-1.5 text-base font-extrabold text-ink">
            <BuddyMark aria-hidden className="size-[18px] text-sub" />{ASSISTANT_NAME}&apos;s plan
          </span>
          {!exam.plan.length && <p className="text-xs text-muted">No study blocks are scheduled before this exam yet.</p>}
          <ol className="flex flex-col">
            {exam.plan.map((step, i) => {
              const first = i === 0;
              const last = i === exam.plan.length - 1;
              return (
                <li key={i} className="relative flex min-w-0 gap-3.5 pb-4 last:pb-0">
                  {!last && <span aria-hidden className="absolute top-4 bottom-0 left-[6px] w-0.5 rounded-[1px] bg-[#ebebeb]" />}
                  <span aria-hidden className={cn("relative z-[1] mt-0.5 size-3.5 shrink-0 rounded-full",
                    first ? "bg-accent shadow-[0_0_0_4px_#e9eeff]" : "border-2 border-disabled bg-surface")} />
                  <div className="flex min-w-0 flex-col gap-0.5">
                    <b title={step.title} className="line-clamp-2 text-[15px] leading-snug break-words text-ink">{step.title}</b>
                    <span className={cn("text-[13px]", first ? "font-bold text-[#2c4bd9]" : "text-muted")}>
                      {first && "Up next · "}{planWhen(step.at, " · ")}{step.detail && ` · ${step.detail}`}
                    </span>
                  </div>
                </li>
              );
            })}
          </ol>
        </div>
      </section>
    </>
  );
}
