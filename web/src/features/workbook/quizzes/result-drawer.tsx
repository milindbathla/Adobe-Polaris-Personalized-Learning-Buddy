import { BuddyMark } from "@/components/ui/buddy-mark";
import Link from "next/link";
import { useState } from "react";
import { Button, buttonClass } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Ring } from "@/components/ui/progress";
import { ROUTES } from "@/lib/constants";
import { Async } from "../shared/async";
import { CodeChip, SectionTitle } from "../shared/ui";
import type { QuizResult, TakenQuiz } from "../types";
import { QuestionReview, type Reviewing } from "./question-review";
import { TrendChart } from "./trend-chart";

export function ResultDrawer({ quiz, onClose }: { quiz: TakenQuiz; onClose: () => void }) {
  const [reviewing, setReviewing] = useState<Reviewing>(null);
  return (
    <Drawer
      title={quiz.topic}
      eyebrow={<CodeChip code={quiz.courseCode === "SKILLS" ? "Skills" : quiz.courseCode}>{quiz.number} · taken {quiz.takenAt}</CodeChip>}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" className="h-11 flex-1" aria-expanded={reviewing === "all"}
            onClick={() => setReviewing(reviewing === "all" ? null : "all")}>
            {reviewing === "all" ? "Hide attempt" : "See attempt"}
          </Button>
          <Link href={`${ROUTES.quiz(quiz.id)}?retake=1`} className={buttonClass({ className: "h-11 flex-1" })}
            // the quiz page keeps a finished result for this tab; a retake starts over
            onClick={() => sessionStorage.removeItem(`quiz:${quiz.id}`)}>Retake quiz</Link>
        </>
      }
    >
      <Async<QuizResult> path={`/api/quizzes/${quiz.id}/result`}>
        {(result) => <Analytics quiz={quiz} result={result} reviewing={reviewing} onReview={setReviewing} />}
      </Async>
    </Drawer>
  );
}

const signed = (n: number) => `${n >= 0 ? "+" : ""}${n.toFixed(1)}`;

function Analytics({ quiz, result, reviewing, onReview }: {
  quiz: TakenQuiz;
  result: QuizResult;
  reviewing: Reviewing;
  onReview: (reviewing: Reviewing) => void;
}) {
  // Class figures need cohort data, which no service holds; the rows show only what is known.
  const deltas = [
    ...(result.classAverage === null ? [] : [[signed(result.score - result.classAverage), `above the class average of ${result.classAverage.toFixed(1)}`]]),
    ...(result.firstAttemptDelta === null ? [] : [[signed(result.firstAttemptDelta), result.firstAttemptDelta > 0 ? "better than your first attempt" : result.firstAttemptDelta < 0 ? "below your first attempt" : "same as your first attempt"]]),
  ];
  const stats = [["Accuracy", `${result.accuracy}%`], ["Time", result.timeTaken], ...(result.rank === null ? [] : [["Rank", result.rank]])];

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-[26px]">
      <section className="flex items-center gap-5">
        <Ring value={result.score * 10} size={108} stroke={10}>
          <span className="grid justify-items-center">
            <b className="text-[28px] leading-none">{result.score}</b>
            <span className="font-normal text-muted">out of 10</span>
          </span>
        </Ring>
        <div className="grid flex-1 gap-2">
          {deltas.map(([v, k]) => (
            <div key={k} className="flex items-center gap-2.5">
              <span className="min-w-[34px] rounded-full bg-text px-2 py-0.5 text-center text-xs font-extrabold text-white">{v}</span>
              <span className="text-[13px] text-sub">{k}</span>
            </div>
          ))}
        </div>
      </section>
      <dl className="grid auto-cols-fr grid-flow-col divide-x divide-[#ededed] rounded-xl border border-[#ededed]">
        {stats.map(([k, v]) => (
          <div key={k} className="px-3 py-2.5">
            <dt className="text-[12px] text-muted">{k}</dt>
            <dd className="text-base font-bold">{v}</dd>
          </div>
        ))}
      </dl>
      <section className="grid gap-3">
        <SectionTitle aside={
          <span className="flex gap-3 text-[12px] text-sub">
            <span className="flex items-center gap-1.5"><span className="size-2.5 rounded-sm bg-text" />You</span>
            {result.parts.some((p) => p.class !== null) && <span className="flex items-center gap-1.5"><span className="size-2.5 rounded-sm bg-disabled" />Class</span>}
          </span>
        }>{result.parts.some((p) => p.class !== null) ? "YOU VS CLASS" : "BY TOPIC"}</SectionTitle>
        {result.parts.map((p) => (
          <div key={p.name} className="grid grid-cols-[88px_1fr_40px] items-center gap-2.5 text-[13px]">
            <span>{p.name}</span>
            <span className="grid gap-[3px]" role="img" aria-label={`You ${p.mine}%${p.class === null ? "" : `, class ${p.class}%`}`}>
              <span className="h-2 rounded-sm bg-text" style={{ width: `${p.mine}%` }} />
              {p.class !== null && <span className="h-2 rounded-sm bg-disabled" style={{ width: `${p.class}%` }} />}
            </span>
            <b className="text-right">{p.mine}%</b>
          </div>
        ))}
      </section>
      <QuestionReview questions={result.questions} reviewing={reviewing} onReview={onReview} />
      <section className="grid gap-2.5">
        <SectionTitle aside={result.trend.length === 1 ? "this quiz" : `last ${result.trend.length} ${quiz.fromNotes ? "attempts" : "quizzes"}`}>
          {quiz.fromNotes ? "YOUR ATTEMPTS" : `TREND IN ${quiz.courseCode === "SKILLS" ? "SKILL QUIZZES" : quiz.courseCode}`}
        </SectionTitle>
        <TrendChart points={result.trend} currentId={quiz.id} />
      </section>
      {result.tip && (
        <p className="flex gap-2.5 rounded-xl bg-fill px-4 py-3.5 text-sm leading-normal">
          <BuddyMark className="mt-0.5 size-4 shrink-0 text-sub" />{result.tip}
        </p>
      )}
    </div>
  );
}
