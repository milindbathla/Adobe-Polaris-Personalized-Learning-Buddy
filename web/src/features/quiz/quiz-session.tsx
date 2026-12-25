"use client";

import { useEffect, useState } from "react";
import { notify } from "@/components/ui/toast";
import { api, ApiError } from "@/lib/api";
import { APP_NAME } from "@/lib/constants";
import { QuizBackdrop } from "./backdrop";
import { QuestionPanel } from "./question-panel";
import { QuizHeader } from "./quiz-header";
import { QuizSummary } from "./quiz-summary";
import { SubmitDialog } from "./submit-dialog";
import type { CodeLanguage, QuizAttempt, QuizResult } from "./types";
import { useCountdown } from "./use-countdown";

const toggle = (list: number[], item: number) => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item]);

export function QuizSession({ quizId, attempt }: { quizId: string; attempt: QuizAttempt }) {
  const total = attempt.questions.length;
  // the quiz's own name in the tab (all quiz pages share one route title otherwise)
  useEffect(() => { document.title = `${attempt.title} · Quiz · ${APP_NAME}`; }, [attempt.title]);
  // This component only mounts in the browser (after the attempt is fetched), so reading storage here is safe.
  // Keyed by the quiz, not the attempt token (new on every load); restored only while the questions are the same.
  const storageKey = `quiz:${quizId}`;
  const questions = JSON.stringify(attempt.questions.map((q) => [q.text, q.options]));
  const [saved] = useState(() => {
    const s = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
    return s?.questions === questions ? s : null;
  });
  // the first load's token and start time are kept, so a reload neither restarts the timer nor the time taken
  const [token] = useState<string>(() => saved?.token ?? attempt.id);
  const [startedAt] = useState<number>(() => saved?.startedAt ?? Date.now());
  const [secondsAtLoad] = useState(() => Math.max(0, attempt.secondsLeft - Math.floor((Date.now() - startedAt) / 1000)));
  const [index, setIndex] = useState<number>(saved?.index ?? attempt.current);
  const [answers, setAnswers] = useState<QuizAttempt["answers"]>(saved?.answers ?? attempt.answers);
  const [flags, setFlags] = useState<number[]>(saved?.flags ?? attempt.flags);
  // the language each code answer is written in (Python unless the student picks another)
  const [languages, setLanguages] = useState<Record<number, CodeLanguage>>(saved?.languages ?? {});
  const [hints, setHints] = useState<number[]>(saved?.hints ?? []);
  const [dialog, setDialog] = useState<"closed" | "confirm" | "timeUp">("closed");
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const [result, setResult] = useState<QuizResult | null>(saved?.done ?? null);

  async function submit() {
    setPending(true);
    setFailed(false);
    try {
      const post = (t: string) => api<QuizResult>(`/api/quizzes/${encodeURIComponent(t)}/attempt`, {
        method: "POST",
        body: JSON.stringify({ answers, flags, hints, languages }),
      });
      // a kept token the server no longer accepts (new signing secret): this load's token has the same questions
      const graded = await post(token).catch((e) => {
        if (e instanceof ApiError && e.status === 404 && token !== attempt.id) return post(attempt.id);
        throw e;
      });
      // kept for this tab, so Back or a reload shows this result instead of starting the quiz again
      sessionStorage.setItem(storageKey, JSON.stringify({ questions, done: graded, token }));
      setResult(graded);
    } catch {
      setFailed(true);
    }
    setPending(false);
  }

  const secondsLeft = useCountdown(secondsAtLoad, !result, () => {
    setDialog("timeUp");
    submit();
  });

  useEffect(() => {
    if (!result) sessionStorage.setItem(storageKey, JSON.stringify({ questions, token, startedAt, index, answers, flags, hints, languages }));
  }, [storageKey, questions, token, startedAt, index, answers, flags, hints, languages, result]);

  if (result) {
    return <QuizSummary quizId={quizId} attemptKey={token} title={attempt.title} result={result} timeUp={dialog === "timeUp"}
      onRetake={() => { sessionStorage.removeItem(storageKey); window.location.reload(); }} />;
  }

  return (
    <div className="relative isolate flex h-dvh min-h-[760px] flex-col items-center gap-2 p-4 sm:p-6">
      <QuizBackdrop />
      <div className="flex min-h-0 w-full max-w-[1080px] flex-1 flex-col overflow-hidden rounded-3xl border border-[#e6e6e6] bg-surface shadow-[0_12px_40px_rgba(0,0,0,0.06)]">
        <QuizHeader title={attempt.title} subtitle={`${total} ${total === 1 ? "question" : "questions"} · ${attempt.difficulty}`} secondsLeft={secondsLeft}
          total={total} current={index} answers={answers} flags={flags} onJump={setIndex} onSubmit={() => setDialog("confirm")} />
        <QuestionPanel quizId={token} question={attempt.questions[index]} index={index} total={total} answered={Object.keys(answers).length}
          answer={answers[index]} flagged={flags.includes(index)} hintShown={hints.includes(index)}
          onPick={(value) => setAnswers({ ...answers, [index]: value })}
          language={languages[index] ?? "python"}
          onLanguage={(lang, code) => { setLanguages({ ...languages, [index]: lang }); setAnswers({ ...answers, [index]: code }); }}
          onFlag={() => setFlags(toggle(flags, index))}
          onHint={() => setHints([...hints, index])}
          onPrevious={() => (index === 0 ? notify("This is the first question.") : setIndex(index - 1))}
          onNext={() => (index === total - 1 ? setDialog("confirm") : setIndex(index + 1))} />
      </div>
      {dialog !== "closed" && (
        <SubmitDialog answered={Object.keys(answers).length} total={total} timeUp={dialog === "timeUp"}
          pending={pending} failed={failed} onCancel={() => { setDialog("closed"); setFailed(false); }} onConfirm={submit} />
      )}
    </div>
  );
}
