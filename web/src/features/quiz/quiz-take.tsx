"use client";

import { BuddyMark } from "@/components/ui/buddy-mark";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ProgressBar } from "@/components/ui/progress";
import { Button, buttonClass } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { notify } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import { QuizBackdrop } from "./backdrop";
import { QuizSession } from "./quiz-session";
import type { QuizAttempt } from "./types";

/** How often to look again while Buddy writes the questions (each one is written and then checked by the model). */
const POLL_MS = 3_000;

export function QuizTake({ quizId }: { quizId: string }) {
  const { data, error, failure, retry } = useApi<QuizAttempt>(`/api/quizzes/${encodeURIComponent(quizId)}/attempt`);
  const preparing = failure instanceof ApiError && failure.code === "QUESTIONS_GENERATING";

  useEffect(() => {
    if (!preparing) return;
    const t = setTimeout(retry, POLL_MS);
    return () => clearTimeout(t);
  }, [preparing, failure, retry]);

  if (data) return <QuizSession quizId={quizId} attempt={data} />;
  // api() puts the status in the message.
  // 422: the id names nothing a quiz can be built from (unknown course or skill)
  if (error?.includes("(404)") || error?.includes("(422)")) return <QuizNotFound reason={failure instanceof ApiError && failure.status === 422 ? failure.detail : ""} />;
  if (preparing) return <Preparing quizId={quizId} onReady={retry} />;
  if (failure instanceof ApiError && failure.code === "QUESTIONS_FAILED") return <WritingFailed quizId={quizId} reason={failure.detail} onStarted={retry} />;
  return (
    <main className="relative isolate mx-auto min-h-dvh w-full max-w-[760px] px-4 py-10">
      <QuizBackdrop />
      <div className="rounded-3xl border border-line bg-surface p-6">
        {error ? <ErrorState message={error} onRetry={retry} /> : <LoadingState label="Loading quiz" />}
      </div>
    </main>
  );
}

/** The quiz's questions are being written: a waiting state with the job's progress that checks again by itself. */
export function Preparing({ quizId, onReady }: { quizId: string; onReady?: () => void }) {
  const [st, setSt] = useState<{ ready: number; total: number; checking: number } | null>(null);
  const ready = useRef(onReady);
  useEffect(() => { ready.current = onReady; }, [onReady]);
  useEffect(() => {
    let alive = true;
    const load = () => api<{ state: string; ready: number; total: number; checking?: number }>(`/api/quizzes/${encodeURIComponent(quizId)}/status`)
      .then((s) => {
        if (!alive) return;
        // open the quiz as soon as it is ready, not at the page's next 10-second look
        if (s.state === "ready") ready.current?.();
        setSt(s.total ? { ready: s.ready, total: s.total, checking: s.checking ?? 0 } : null);
      }).catch(() => undefined);
    load();
    const t = setInterval(load, 2000);  // often enough to show the questions counting up
    return () => { alive = false; clearInterval(t); };
  }, [quizId]);
  // The questions are written side by side and each is ready only after its checks, so "ready" alone stays at 0
  // for most of the wait; a question being checked counts half.
  const pct = st ? Math.min(99, Math.round(((st.ready + st.checking / 2) / st.total) * 100)) : 0;
  const detail = !st ? "Polaris is writing and checking the questions."
    : st.ready === 0 && st.checking === 0 ? `Writing ${st.total} questions…`
    : `${st.ready} of ${st.total} questions are ready${st.checking ? `, ${st.checking} being checked` : ""}.`;
  return (
    <main className="relative isolate grid min-h-dvh w-full place-items-center px-4">
      <QuizBackdrop />
      <div role="status" className="grid w-full max-w-[460px] justify-items-start gap-3 rounded-2xl border border-line bg-surface p-8">
        <span aria-hidden className="grid size-10 animate-pulse place-items-center rounded-full bg-fill"><BuddyMark className="size-5" /></span>
        <h1 className="text-[24px] font-extrabold text-ink">Preparing your quiz</h1>
        <p className="text-base text-sub">{detail}</p>
        <div className="grid w-full gap-1">
          {st ? <ProgressBar value={pct} label={`Questions ready: ${st.ready} of ${st.total}`} />
            : <span aria-hidden className="block h-2 w-full overflow-hidden rounded-full bg-fill"><span className="block h-full w-1/3 animate-pulse rounded-full bg-text" /></span>}
          <span className="text-right text-xs text-muted tabular-nums">{st ? `${pct}%` : "Starting…"}</span>
        </div>
        <p className="text-sm text-muted">This page checks again every few seconds and opens the quiz when it is ready. It usually takes a minute or two.</p>
        <Link href={`${ROUTES.workbook}?tab=quizzes`} className={buttonClass({ variant: "secondary", className: "mt-2" })}>Back to Workbook</Link>
      </div>
    </main>
  );
}

/** The job ended with no usable question. Another is written only when the student asks: each one calls the model. */
export function WritingFailed({ quizId, reason, onStarted }: { quizId: string; reason: string; onStarted: () => void }) {
  const [pending, setPending] = useState(false);
  async function again() {
    setPending(true);
    try {
      await api(`/api/quizzes/${encodeURIComponent(quizId)}/status?retry=1`);
      onStarted();
    } catch (e) {
      notify(e instanceof ApiError && e.detail ? e.detail : "That didn’t work. Please try again.");
      setPending(false);
    }
  }
  return (
    <main className="relative isolate grid min-h-dvh place-items-center px-4">
      <QuizBackdrop />
      <div role="alert" className="grid w-full max-w-[460px] justify-items-start gap-3 rounded-2xl border border-line bg-surface p-8">
        <h1 className="text-[24px] font-extrabold text-ink">Quiz not ready</h1>
        <p className="text-base text-sub">{reason}</p>
        <div className="mt-2 flex flex-wrap gap-2">
          <Button disabled={pending} onClick={() => void again()}>{pending ? "Starting…" : "Try again"}</Button>
          <Link href={`${ROUTES.workbook}?tab=quizzes`} className={buttonClass({ variant: "secondary" })}>Back to Workbook</Link>
        </div>
      </div>
    </main>
  );
}

export function QuizNotFound({ reason }: { reason: string }) {
  return (
    <main className="relative isolate grid min-h-dvh place-items-center px-4">
      <QuizBackdrop />
      <div className="grid w-full max-w-[460px] justify-items-start gap-3 rounded-2xl border border-line bg-surface p-8">
        <h1 className="text-[28px] font-extrabold text-ink">Quiz not found</h1>
        <p className="text-base text-sub">{reason || "This quiz doesn’t exist or has been removed."} Pick another from your Workbook.</p>
        <Link href={`${ROUTES.workbook}?tab=quizzes`} className={buttonClass({ className: "mt-2" })}>Go to Workbook</Link>
      </div>
    </main>
  );
}
