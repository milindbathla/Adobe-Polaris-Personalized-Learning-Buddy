import { ArrowRight, Flag } from "lucide-react";
import { useState } from "react";
import { cn } from "@/lib/cn";
import { BuddyRow } from "./buddy-row";
import { CodeRun } from "./code-run";
import { LANGUAGE_LABEL, type CodeLanguage, type QuizAnswer, type QuizQuestion } from "./types";
import { CodeEditor } from "@/components/ui/code-editor";
import { RichText } from "@/components/ui/rich-text";

interface Props {
  quizId: string;
  question: QuizQuestion;
  index: number;
  total: number;
  answered: number;
  answer: QuizAnswer | undefined;
  flagged: boolean;
  hintShown: boolean;
  onPick: (answer: QuizAnswer) => void;
  onFlag: () => void;
  onHint: () => void;
  onPrevious: () => void;
  onNext: () => void;
  language: CodeLanguage;
  /** switch a code answer's language; `code` is what the editor holds afterwards */
  onLanguage: (language: CodeLanguage, code: string) => void;
}

export function QuestionPanel({ quizId, question, index, total, answered, answer, flagged, hintShown, onPick, onFlag, onHint, onPrevious, onNext, language, onLanguage }: Props) {
  // The dot of the option just picked pops once; cleared when it ends so returning to a question does not replay it.
  const [popped, setPopped] = useState<string | null>(null);
  const pct = total ? Math.round((answered / total) * 100) : 0;
  return (
    <main className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto px-4 pt-2 pb-6 sm:px-6">
        <div className="mx-auto flex w-full max-w-[760px] flex-col gap-3.5 py-[22px]">
          <div className="flex gap-3">
            <span aria-hidden className="w-7 flex-none text-lg leading-[1.4] font-bold text-muted">{index + 1}.</span>
            <div id="question-text" role="heading" aria-level={2} className="min-w-0 flex-1 text-lg leading-[1.4] font-bold text-pretty text-ink">
              <span className="sr-only">Question {index + 1} of {total}. </span><RichText text={question.text} />
            </div>
          </div>
          <div className="flex flex-col gap-3.5 sm:pl-10">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="rounded-full bg-fill px-2.5 py-0.5 text-xs font-bold text-sub">{question.kind}</span>
              <button type="button" onClick={onFlag} aria-pressed={flagged}
                className={cn("ml-auto flex h-[30px] items-center gap-1.5 rounded-full border px-3 text-[13px] font-bold",
                  flagged ? "border-text bg-text text-white" : "border-line-strong bg-surface text-sub hover:bg-fill")}>
                <Flag size={13} aria-hidden />{flagged ? "Flagged" : "Flag"}
              </button>
            </div>
            {question.format === "numeric" && (
              <label className="flex max-w-sm items-center gap-2 rounded-xl border-[1.5px] border-line-strong bg-surface px-3 py-2 focus-within:border-accent focus-within:ring-3 focus-within:ring-accent/15">
                <span className="sr-only">Your answer</span>
                <input inputMode="decimal" autoComplete="off" value={typeof answer === "string" ? answer : ""}
                  onChange={(e) => onPick(e.target.value.slice(0, 40))} placeholder="Type a number, e.g. 4.2e3"
                  className="h-9 min-w-0 flex-1 bg-transparent text-[15px] outline-none" />
                {question.unit && <span className="text-sm font-bold text-sub">{question.unit}</span>}
              </label>
            )}
            {question.format === "code" && (
              <div className="grid gap-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label htmlFor={`code-${index}`} className="text-xs font-bold text-muted">Your solution ({LANGUAGE_LABEL[language]}). Submitting runs it against the sample tests and more hidden ones in a sandbox.</label>
                  {Object.keys(question.starters ?? {}).length > 1 && (
                    <label className="flex items-center gap-1.5 text-xs font-bold text-muted">Language
                      <select value={language} className="h-7 rounded-md border border-line bg-surface px-1.5 text-xs text-ink"
                        onChange={(e) => {
                          const next = e.target.value as CodeLanguage;
                          const current = typeof answer === "string" ? answer : starterOf(question, language);
                          // the editor's code is replaced by the new language's starter; ask only when it holds the student's own work
                          if (current.trim() !== starterOf(question, language).trim()
                            && !window.confirm(`Switch to ${LANGUAGE_LABEL[next]}? Your ${LANGUAGE_LABEL[language]} code will be replaced.`)) return;
                          onLanguage(next, starterOf(question, next));
                        }}>
                        {(Object.keys(question.starters ?? {}) as CodeLanguage[]).map((l) => <option key={l} value={l}>{LANGUAGE_LABEL[l]}</option>)}
                      </select>
                    </label>
                  )}
                </div>
                <CodeEditor id={`code-${index}`} value={typeof answer === "string" ? answer : starterOf(question, language)} onChange={onPick} language={language === "cpp" ? "cpp" : language} />
                <CodeRun quizId={quizId} index={index} question={question} language={language} code={typeof answer === "string" ? answer : starterOf(question, language)} />
              </div>
            )}
            {question.format === "mcq" && <div role="radiogroup" aria-labelledby="question-text" className="grid gap-2.5 sm:grid-cols-2">
              {question.options.map((option, k) => {
                const on = answer === k;
                return (
                  <label key={`${index}-${k}`} className={cn(
                    "flex min-h-12 cursor-pointer items-center gap-3 rounded-xl border-[1.5px] px-3.5 py-2.5 has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent",
                    on ? "border-accent bg-[#eef2ff]" : "border-line-strong bg-surface hover:border-[#8fa6ff]")}>
                    <input type="radio" name={`question-${index}`} checked={on} onChange={() => { setPopped(`${index}-${k}`); onPick(k); }} className="sr-only" />
                    <span aria-hidden onAnimationEnd={() => setPopped(null)} className={cn("size-[18px] shrink-0 rounded-full bg-surface", on && popped === `${index}-${k}` && "pop", on ? "border-[6px] border-accent" : "border-[1.5px] border-faint")} />
                    <RichText text={option} block={false} className="min-w-0 text-base break-words" />
                  </label>
                );
              })}
            </div>}
            {!hintShown && (
              <div className="flex flex-wrap items-center gap-2.5 border-t border-fill pt-3 text-[13px] text-muted">
                <span className="mr-auto">Stuck? Hints are noted in your result.</span>
                <button type="button" onClick={onHint} className="h-8 rounded-full border border-line-strong bg-surface px-3.5 text-[13px] font-bold text-text hover:bg-fill">Show hint</button>
              </div>
            )}
          </div>
          {/* The live region stays mounted so a new hint is announced. */}
          <div role="status" className="empty:hidden sm:pl-10">
            {hintShown && <BuddyRow className="max-w-[680px] text-[15px] leading-[1.45] text-ink"><RichText text={question.hint} /></BuddyRow>}
          </div>
        </div>
      </div>

      <div className="flex flex-none flex-wrap items-center gap-x-4 gap-y-3 border-t border-[#ededed] px-4 py-4 sm:px-6">
        <span className="text-sm font-bold text-ink">{answered} of {total} answered</span>
        <span aria-hidden className="h-1.5 min-w-16 flex-1 overflow-hidden rounded-full bg-[#ebebeb]">
          <span className="block h-full bg-accent" style={{ width: `${pct}%` }} />
        </span>
        <button type="button" onClick={onPrevious}
          className="h-11 rounded-full border-[1.5px] border-line-strong bg-surface px-5 text-[15px] font-bold text-ink hover:bg-hover">Previous</button>
        {index === total - 1 ? (
          <button type="button" onClick={onNext} className="h-11 rounded-full bg-accent px-6 text-[15px] font-bold text-white hover:brightness-95">Submit answers</button>
        ) : (
          <button type="button" onClick={onNext}
            className="flex h-11 items-center gap-2 rounded-full bg-text px-5 text-[15px] font-bold text-white hover:bg-ink">
            Next question<ArrowRight size={16} aria-hidden />
          </button>
        )}
      </div>
    </main>
  );
}

/** The starting code for a code question in one language (Python's is the stem's signature). */
function starterOf(question: QuizQuestion, language: CodeLanguage) {
  return question.starters?.[language] ?? question.starter ?? "";
}
