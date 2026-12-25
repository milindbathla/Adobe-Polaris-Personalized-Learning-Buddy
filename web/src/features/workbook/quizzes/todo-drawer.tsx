"use client";

import { ArrowRight, Loader2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { buttonClass } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { ProgressBar } from "@/components/ui/progress";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import { CodeChip, ResourceList, SectionTitle } from "../shared/ui";
import type { TodoQuiz } from "../types";

interface Status { state: "ready" | "preparing" | "idle" | "failed"; ready: number; total: number }

/** Opening a quiz starts writing its questions in the background (a job in the assessment engine) and shows how far
 *  it has got; nothing waits for the model, and Start is offered once the questions are ready. */
function useQuizStatus(quizId: string) {
  const [status, setStatus] = useState<Status | null>(null);
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = (start: boolean) =>
      api<Status>(`/api/quizzes/${encodeURIComponent(quizId)}/status${start ? "?start=1" : ""}`)
        .then((s) => {
          if (!alive) return;
          setStatus(s);
          if (s.state === "preparing") timer = setTimeout(() => poll(false), 2000);
        })
        .catch(() => alive && setStatus({ state: "idle", ready: 0, total: 0 }));
    poll(true);
    return () => { alive = false; clearTimeout(timer); };
  }, [quizId]);
  return status;
}

export function TodoDrawer({ quiz, practiceId, onClose }: { quiz: TodoQuiz; practiceId: string; onClose: () => void }) {
  const stats = [["Questions", quiz.questionCount], ["Time", `${quiz.minutes} min`], ["Level", quiz.level]];
  const status = useQuizStatus(quiz.id);
  const ready = status?.state === "ready";
  const failed = status?.state === "failed";
  return (
    <Drawer
      title={quiz.topic}
      eyebrow={<CodeChip code={quiz.courseCode}>{quiz.number} · {ready ? "Ready now" : failed ? "Not ready" : status?.state === "preparing" ? `Preparing ${status.ready} of ${status.total}` : quiz.availability}</CodeChip>}
      onClose={onClose}
      footer={
        <>
          {!quiz.fromNotes && <Link href={ROUTES.quiz(practiceId)} className={buttonClass({ variant: "secondary", className: "h-11 flex-1" })}>Practice first</Link>}
          {ready ? (
            <Link href={ROUTES.quiz(quiz.id)} className={buttonClass({ className: "h-11 flex-[1.4]" })}>
              Start quiz<ArrowRight className="nudge-x size-4" />
            </Link>
          ) : (
            <Link href={ROUTES.quiz(quiz.id)} aria-describedby="quiz-prep" className={buttonClass({ variant: "secondary", className: cn("h-11 flex-[1.4]") })}>
              {failed ? "Open quiz" : <><Loader2 className="size-4 animate-spin" />{status?.state === "preparing" ? `Preparing ${status.ready}/${status.total}` : "Checking…"}</>}
            </Link>
          )}
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
        {!ready && status?.state === "preparing" && (
          <ProgressBar value={status.total ? (status.ready / status.total) * 100 : 0} label={`Questions ready: ${status.ready} of ${status.total}`} />
        )}
        {!ready && (
          <p id="quiz-prep" role="status" className="rounded-xl bg-page px-3.5 py-3 text-[13px] text-sub">
            {status?.state === "preparing"
              ? `Polaris is writing and checking the questions in the background (${status.ready} of ${status.total} ready). You can close this and come back, or open the quiz and it will start when they are ready.`
              : failed ? "Polaris couldn’t write any usable questions this time. Open the quiz to try again."
              : "Checking whether the questions are ready…"}
          </p>
        )}
        <dl className="grid grid-cols-3 gap-2">
          {stats.map(([k, v]) => (
            <div key={k} className="rounded-xl bg-page p-3">
              <dt className="text-[12px] text-muted">{k}</dt>
              <dd className="text-lg font-bold">{v}</dd>
            </div>
          ))}
        </dl>
        <section>
          <SectionTitle>WHAT IT COVERS</SectionTitle>
          <ul>
            {quiz.covers.map((c) => (
              <li key={c.name} className="flex justify-between gap-2.5 border-b border-fill py-2 text-sm">
                <span>{c.name}</span><span className="text-muted">{c.count} questions</span>
              </li>
            ))}
          </ul>
        </section>
        <section>
          <SectionTitle>BUILT FROM</SectionTitle>
          <ResourceList resources={quiz.sources} />
        </section>
        <section className="grid gap-1.5">
          <SectionTitle>BEFORE YOU START</SectionTitle>
          <p className="text-[13px] leading-normal text-sub">
            {quiz.fromNotes ? "Practice only: take it as often as you like, and your mastery levels stay as they are." : "One attempt counts for marks."} Timer starts when you press Start. You can flag questions and come back.
          </p>
        </section>
      </div>
    </Drawer>
  );
}
