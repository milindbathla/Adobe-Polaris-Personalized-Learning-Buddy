"use client";

import { ArrowLeft, ArrowRight, Check, Circle, MessagesSquare, Mic } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Button, buttonClass } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { ListenButton } from "@/components/voice/listen-button";
import { MicButton } from "@/components/voice/mic-button";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { BuddyRow } from "@/features/quiz/buddy-row";
import { Preparing, QuizNotFound, WritingFailed } from "@/features/quiz/quiz-take";
import { ROUTES } from "@/lib/constants";
import type { TeachbackQuestion } from "@/server/backend/quizbook";
import { VoiceStage } from "./voice-stage";

const POLL_MS = 10_000;

interface Judged { score: number; points: { label: string; met: boolean }[]; model: string }

/** A teach-back on one course: the assessment engine writes the questions and judges each answer against its rubric. */
export function TeachbackTake({ quizId }: { quizId: string }) {
  const { data, error, failure, retry } = useApi<{ title: string; course: string; questions: TeachbackQuestion[] }>(`/api/teachback/${encodeURIComponent(quizId)}`);
  const preparing = failure instanceof ApiError && failure.code === "QUESTIONS_GENERATING";

  useEffect(() => {
    if (!preparing) return;
    const t = setTimeout(retry, POLL_MS);
    return () => clearTimeout(t);
  }, [preparing, failure, retry]);

  if (data?.questions.length) return <TeachbackSession quizId={quizId} title={data.title} course={data.course} questions={data.questions} />;
  if (data || error?.includes("(404)") || error?.includes("(422)")) return <QuizNotFound reason={failure instanceof ApiError && failure.status === 422 ? failure.detail : ""} />;
  if (preparing) return <Preparing quizId={quizId} />;
  if (failure instanceof ApiError && failure.code === "QUESTIONS_FAILED") return <WritingFailed quizId={quizId} reason={failure.detail} onStarted={retry} />;
  return (
    <main className="mx-auto w-full max-w-[760px] px-4 py-10">
      {error ? <ErrorState message={error} onRetry={retry} /> : <LoadingState label="Loading teach-back" />}
    </main>
  );
}

function TeachbackSession({ quizId, title, course, questions }: { quizId: string; title: string; course: string; questions: TeachbackQuestion[] }) {
  const [index, setIndex] = useState(0);
  const [answers, setAnswers] = useState(() => questions.map(() => ""));
  const [results, setResults] = useState<(Judged | null)[]>(() => questions.map(() => null));
  const [judging, setJudging] = useState(false);
  const [problem, setProblem] = useState("");
  const [typing, setTyping] = useState(false);
  const q = questions[index];
  const answer = answers[index];
  const result = results[index];
  const set = <T,>(list: T[], value: T) => list.map((x, i) => (i === index ? value : x));

  function write(value: string) {
    setAnswers((a) => set(a, value));
    setResults((r) => set(r, null));
  }

  async function check() {
    setJudging(true);
    setProblem("");
    try {
      const r = await api<Judged>(`/api/teachback/${encodeURIComponent(quizId)}/judge`, {
        method: "POST", body: JSON.stringify({ itemId: q.itemId, answer }),
      });
      setResults((x) => set(x, r));
    } catch (e) {
      setProblem(e instanceof ApiError && e.detail ? e.detail : "Your answer couldn’t be checked just now. Try again.");
    }
    setJudging(false);
  }

  const checkButton = (
    <Button variant="accent" className="ml-auto h-11" disabled={!answer.trim() || judging} onClick={() => void check()}>
      {judging ? "Checking…" : "Check my answer"}
    </Button>
  );

  return (
    <div className="flex min-h-dvh flex-col items-center gap-2 bg-page p-4 sm:p-6">
      <div className="flex w-full max-w-[1080px] flex-1 flex-col overflow-hidden rounded-3xl border border-[#e6e6e6] bg-surface shadow-[0_12px_40px_rgba(0,0,0,0.06)]">
        <header className="flex flex-wrap items-center gap-x-5 gap-y-3 border-b border-[#ededed] px-4 py-[18px] sm:px-6">
          <div className="mr-auto flex flex-col gap-0.5">
            <span className="text-[13px] font-bold text-violet-ink">Explain it out loud · {course}</span>
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-2xl leading-tight font-extrabold text-ink">{title}</h1>
              <span className="flex h-7 items-center gap-1.5 rounded-full bg-[#f3eafc] pr-3 pl-2.5 text-[13px] font-bold text-[#6f34ad]">
                <MessagesSquare size={14} aria-hidden />Teach-back
              </span>
            </div>
          </div>
          <Link href={`${ROUTES.workbook}?tab=quizzes`} className="flex h-11 items-center rounded-full bg-text px-5 text-[15px] font-bold text-white hover:bg-ink">Leave</Link>
        </header>

        <main className="mx-auto flex w-full max-w-[828px] flex-1 flex-col gap-[18px] px-4 py-7 sm:px-6">
          <BuddyRow className="max-w-[680px]">
            <p className="text-xs font-bold tracking-[0.05em] text-muted uppercase">Question {index + 1} of {questions.length} · {q.topic}</p>
            <h2 id="question-text" className="mt-2 mb-3 text-[17px] leading-[1.45] text-pretty text-ink">{q.text}</h2>
            <ListenButton key={index} text={q.text} label="Read aloud" />
          </BuddyRow>

          {result ? null : !typing && !answer ? (
            <VoiceStage key={index} terms={q.terms} onTypeInstead={() => setTyping(true)} onText={write} />
          ) : !typing ? (
            <div className="rounded-[20px] border border-line bg-surface p-4">
              <p className="text-sm font-bold text-ink">What I heard</p>
              <p className="mt-2 text-[15px] leading-normal text-ink">{answer}</p>
              <div className="mt-3 flex flex-wrap items-center gap-2.5">
                <Button variant="secondary" className="h-11" onClick={() => write("")}><Mic aria-hidden className="size-4" />Say it again</Button>
                <Button variant="secondary" className="h-11" onClick={() => setTyping(true)}>Edit words</Button>
                {checkButton}
              </div>
            </div>
          ) : (
            <div className="rounded-[20px] border border-line bg-surface p-4">
              <label htmlFor="answer" className="text-sm font-bold text-ink">Your answer</label>
              <textarea id="answer" name="answer" autoComplete="off" value={answer} onChange={(e) => write(e.target.value)} rows={5} maxLength={4000}
                placeholder="Speak or type, then fix any word heard wrongly…"
                className="mt-2 w-full resize-y rounded-xl border border-line-strong bg-surface p-3 text-[15px] leading-normal text-ink" />
              <div className="mt-3 flex flex-wrap items-center gap-2.5">
                <MicButton key={index} showLabel label="Answer by voice" terms={q.terms} onText={(text) => write(`${answer} ${text}`.trim())} />
                {checkButton}
              </div>
            </div>
          )}

          <div role="status" className="empty:hidden">
            {problem && <p className="text-sm font-semibold text-ink">{problem}</p>}
            {result && (
              <BuddyRow className="max-w-[680px]">
                <p className="text-sm font-bold text-ink">Key ideas to cover <span className="font-normal text-muted">· {result.score}% covered</span></p>
                <ul className="mt-2 grid gap-1.5">
                  {result.points.map((p) => {
                    const Icon = p.met ? Check : Circle;
                    return (
                      <li key={p.label} className="flex items-start gap-2 text-sm text-ink">
                        <Icon aria-hidden className={p.met ? "pop mt-0.5 size-4 shrink-0" : "mt-0.5 size-4 shrink-0 text-faint"} />
                        <span>{p.label}<span className="text-muted">{p.met ? " · covered" : " · missing"}</span></span>
                      </li>
                    );
                  })}
                </ul>
                {result.model && (<>
                  <p className="mt-3 text-sm font-bold text-ink">One good answer</p>
                  <p className="fade-in mt-1 mb-3 text-sm leading-normal text-sub" style={{ animationDelay: "300ms" }}>{result.model}</p>
                  <ListenButton key={index} text={result.model} />
                </>)}
              </BuddyRow>
            )}
          </div>

          <div className="mt-auto flex flex-wrap justify-end gap-2.5">
            <Button variant="secondary" disabled={index === 0} onClick={() => { setIndex(index - 1); setTyping(false); setProblem(""); }}>
              <ArrowLeft aria-hidden className="size-4" />Previous
            </Button>
            {index < questions.length - 1 ? (
              <Button onClick={() => { setIndex(index + 1); setTyping(false); setProblem(""); }}>Next question<ArrowRight aria-hidden className="size-4" /></Button>
            ) : (
              <Link href={`${ROUTES.workbook}?tab=quizzes`} className={buttonClass()}>Finish</Link>
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
