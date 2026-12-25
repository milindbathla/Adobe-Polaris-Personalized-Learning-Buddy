import { cn } from "@/lib/cn";
import { SectionTitle } from "../shared/ui";
import type { QuizResult } from "../types";
import { RichText } from "@/components/ui/rich-text";

const SLOW_SECONDS = 95;

/** A question number, the whole attempt, or nothing. */
export type Reviewing = number | "all" | null;

const timeTaken = (seconds: number) => `${Math.floor(seconds / 60)}m ${seconds % 60}s`;

export function QuestionReview({ questions, reviewing, onReview }: {
  questions: QuizResult["questions"];
  reviewing: Reviewing;
  onReview: (reviewing: Reviewing) => void;
}) {
  const right = questions.filter((q) => q.correct).length;
  const look = questions
    .filter((q) => !q.correct || (q.seconds ?? 0) >= SLOW_SECONDS)
    .sort((a, b) => Number(a.correct) - Number(b.correct))
    .slice(0, 3);

  return (
    <section className="grid gap-2.5">
      <SectionTitle aside={`${right} right · ${questions.length - right} wrong`}>QUESTIONS</SectionTitle>
      <ol className="grid grid-cols-10 gap-[5px]">
        {questions.map((q) => (
          <li key={q.n} className="grid justify-items-center gap-1">
            <button type="button" aria-label={`Review Q${q.n}, ${q.correct ? "right" : "wrong"}`} aria-pressed={reviewing === q.n}
              onClick={() => onReview(reviewing === q.n ? null : q.n)}
              className={cn("grid h-[30px] w-full place-items-center rounded-lg text-sm font-extrabold",
                q.correct ? "bg-text text-white" : "border-2 border-text")}>
              {q.correct ? "✓" : "✕"}
            </button>
            <span className="text-[12px] text-muted">Q{q.n}</span>
          </li>
        ))}
      </ol>
      {reviewing !== null && (
        // Keyed so that each new selection scrolls into view.
        <div key={reviewing} ref={(el) => el?.scrollIntoView({ block: "nearest" })} className="grid gap-2">
          {questions.filter((q) => reviewing === "all" || q.n === reviewing).map((q) => (
            <article key={q.n} className="grid gap-1 rounded-xl bg-page px-4 py-3 text-sm">
              <b>Q{q.n} · <RichText text={q.title} block={false} /></b>
              <span className="text-xs text-muted">{q.correct ? "Right" : "Wrong"}{q.seconds !== undefined && ` · ${timeTaken(q.seconds)}`}</span>
              {q.given && <span>Your answer: <b><RichText text={q.given} block={false} /></b></span>}
              {!q.correct && q.answer && <span>Right answer: <b><RichText text={q.answer} block={false} /></b></span>}
              {q.feedback && <p className="text-sub"><RichText text={q.feedback} /></p>}
            </article>
          ))}
        </div>
      )}
      {look.length > 0 && (
        <div className="mt-1">
          <h4 className="pb-0.5 text-xs font-bold text-sub">Worth a second look</h4>
          {look.map((q) => (
            <div key={q.n} className="flex items-center gap-3 border-b border-fill py-2.5">
              <span className={cn("grid h-7 w-9 shrink-0 place-items-center rounded-[7px] text-xs font-extrabold",
                q.correct ? "bg-fill text-sub" : "border-2 border-text")}>
                Q{q.n}
              </span>
              <span className="mr-auto grid">
                <RichText text={q.title} block={false} className="text-sm font-semibold" />
                <span className="text-xs text-muted">
                  {q.correct ? "Right, but slow" : "Wrong"}{q.seconds !== undefined && ` · ${timeTaken(q.seconds)}`}
                </span>
              </span>
              <button type="button" aria-label={`Review Q${q.n}`} onClick={() => onReview(q.n)} className="text-[13px] font-bold underline">Review</button>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
