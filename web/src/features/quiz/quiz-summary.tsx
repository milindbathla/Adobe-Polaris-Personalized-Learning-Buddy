"use client";

import { ArrowDownRight, ArrowUpRight, Check, ChevronDown, Minus, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { buttonClass } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import { track } from "@/lib/track";
import { QuizBackdrop } from "./backdrop";
import { BuddyRow } from "./buddy-row";
import { FeedbackPrompt } from "./feedback-prompt";
import type { QuizResult } from "./types";
import { RichText } from "@/components/ui/rich-text";

const GOOD = "#16a34a";
const BAD = "#dc2626";
/** A wrong answer shakes first; the right answer and the explanation then fade in. */
const AFTER_SHAKE = { animationDelay: "300ms" };

/** QUIZ-010: the result: score, how each tested skill moved, and every question right or wrong with the answer. */
export function QuizSummary({ title, result, timeUp, quizId, attemptKey, onRetake }: { title: string; result: QuizResult; timeUp: boolean; quizId: string; attemptKey: string; onRetake: () => void }) {
  const questions = result.questions ?? [];
  const right = questions.filter((q) => q.correct).length;
  const score = result.score ?? 0;
  // Each skill this quiz tested, with its mastery before and after, kept for the Metrics page (once per attempt).
  useEffect(() => {
    const skills = result.skills ?? [];
    if (!skills.length) return;
    try {
      if (sessionStorage.getItem(`metrics:mastery:${attemptKey}`)) return;
      sessionStorage.setItem(`metrics:mastery:${attemptKey}`, "1");
    } catch { return; }
    for (const s of skills) track({ kind: "mastery", skill: s.id, before: s.before, after: s.after, ref: quizId });
  }, [quizId, attemptKey, result.skills]);
  return (
    <main className="relative isolate flex min-h-dvh flex-col items-center gap-4 px-4 py-10">
      <QuizBackdrop />
      <BuddyRow className="w-[min(720px,calc(100vw-76px))]">
        <div className="grid gap-5 p-2">
          <header className="flex flex-wrap items-center gap-5">
            {result.answered > 0 && <ScoreRing value={score} />}
            <div className="grid min-w-0 flex-1 gap-1">
              <p className="text-[13px] text-muted">{title}</p>
              <h1 ref={(el) => el?.focus()} tabIndex={-1} className="text-[26px] leading-tight font-extrabold text-ink outline-none!">
                {timeUp ? "Time’s up. Quiz submitted." : score >= 80 ? "Great work" : score >= 50 ? "Good effort" : "Quiz submitted"}
              </h1>
              <p className="text-sm text-sub">
                {questions.length ? `${right} of ${questions.length} right` : `You answered ${result.answered} of ${result.total}`}
                {result.answered < result.total && ` · ${result.total - result.answered} skipped (not counted)`}
                {` · Flagged ${result.flagged} · Hints ${result.hintsUsed}`}
              </p>
            </div>
          </header>

          {!!result.skills?.length && (
            <section aria-label="How your skills moved" className="grid gap-2.5">
              <h2 className="text-[12px] font-bold tracking-widest text-muted uppercase">What moved</h2>
              <ul className="grid gap-2">
                {result.skills.map((s) => <SkillChange key={s.id} {...s} />)}
              </ul>
              <p className="text-xs text-muted">Your skill levels update with every answer. Your plan adapts to them: weak skills get more study time.</p>
            </section>
          )}

          {questions.length > 0 && (
            <section aria-label="Question review" className="grid gap-2">
              <h2 className="text-[12px] font-bold tracking-widest text-muted uppercase">Question by question</h2>
              <ol className="grid gap-2">
                {questions.map((q) => <Review key={q.n} q={q} code={result.codeResults?.find((c) => c.question === q.n)} />)}
              </ol>
            </section>
          )}

          <FeedbackPrompt quizId={quizId} />

          <div className="flex flex-wrap gap-2">
            <Link href={`${ROUTES.workbook}?tab=quizzes`} className={buttonClass()}>Back to Workbook</Link>
            <Link href={`${ROUTES.progress}?tab=gaps`} className={buttonClass({ variant: "secondary" })}>See my skill gaps</Link>
            <button type="button" onClick={onRetake} className={buttonClass({ variant: "secondary" })}>Take it again</button>
          </div>
        </div>
      </BuddyRow>
    </main>
  );
}

function ScoreRing({ value }: { value: number }) {
  const r = 34;
  const c = 2 * Math.PI * r;
  const tone = value >= 80 ? GOOD : value >= 50 ? "#d97706" : BAD;
  return (
    <span className="relative grid size-[84px] shrink-0 place-items-center" role="img" aria-label={`Score ${value}%`}>
      <svg viewBox="0 0 84 84" className="absolute inset-0 -rotate-90">
        <circle cx={42} cy={42} r={r} fill="none" strokeWidth={8} className="stroke-fill" />
        <circle cx={42} cy={42} r={r} fill="none" strokeWidth={8} stroke={tone} strokeLinecap="round" strokeDasharray={`${(value / 100) * c} ${c}`} />
      </svg>
      <b className="text-xl text-ink tabular-nums">{value}%</b>
    </span>
  );
}

function SkillChange({ name, before, after }: { name: string; before: number; after: number }) {
  const d = after - before;
  const Icon = d > 0 ? ArrowUpRight : d < 0 ? ArrowDownRight : Minus;
  const tone = d > 0 ? GOOD : d < 0 ? BAD : undefined;
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)_5.5rem] items-center gap-3 rounded-xl border border-line bg-surface px-3.5 py-2.5">
      <b className="truncate text-sm text-ink" title={name}>{name}</b>
      {/* before as a faint bar, after on top; the change in colour between them */}
      <span className="relative h-2.5 overflow-hidden rounded-full bg-fill" role="img" aria-label={`${name}: ${before}% to ${after}%`}>
        <span className="absolute inset-y-0 left-0 rounded-full bg-line-strong" style={{ width: `${Math.max(before, after)}%` }} />
        <span className="absolute inset-y-0 left-0 rounded-full bg-text" style={{ width: `${Math.min(before, after)}%` }} />
        {d !== 0 && <span className="absolute inset-y-0" style={{ left: `${Math.min(before, after)}%`, width: `${Math.abs(d)}%`, background: tone }} />}
      </span>
      <span className="flex items-center justify-end gap-1 text-sm font-bold tabular-nums" style={{ color: tone }}>
        <Icon aria-hidden className="size-4" />{d === 0 ? <span className="font-normal text-muted">at {after}%</span> : <>{d > 0 ? "+" : ""}{d} <span className="font-normal text-muted">→ {after}%</span></>}
      </span>
    </li>
  );
}

function Review({ q, code }: { q: NonNullable<QuizResult["questions"]>[number]; code?: NonNullable<QuizResult["codeResults"]>[number] }) {
  const [open, setOpen] = useState(!q.correct);
  return (
    <li className={cn("rounded-xl border bg-surface", q.correct ? "border-line" : "border-[#fecaca]")}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex w-full items-start gap-3 p-3.5 text-left">
        <span aria-hidden className={cn("mt-0.5 grid size-6 shrink-0 place-items-center rounded-full text-white", q.correct ? "pop" : "shake")} style={{ background: q.correct ? GOOD : BAD }}>
          {q.correct ? <Check className="tick-draw size-3.5" /> : <X className="size-3.5" />}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-xs font-bold text-muted">Question {q.n + 1} · {q.correct ? "Right" : q.score > 0 ? `Partly right (${q.score}%)` : "Wrong"}</span>
          <span className={cn("block text-sm text-ink", !open && "line-clamp-1")}><RichText text={open ? q.text : q.text.replace(/```[\s\S]*?```/g, "[code]")} block={open} /></span>
        </span>
        <ChevronDown aria-hidden className={cn("mt-1 size-4 shrink-0 text-muted transition-transform", open && "rotate-180")} />
      </button>
      {open && (
        <div className="fade-in grid gap-2 border-t border-fill px-3.5 pt-2.5 pb-3.5 pl-[50px] text-sm">
          {q.format !== "code" && (
            <dl className="grid gap-1">
              <div className="flex gap-2"><dt className="w-28 shrink-0 text-muted">Your answer</dt><dd className="font-bold" style={{ color: q.correct ? GOOD : BAD }}><RichText text={q.given || "—"} block={false} /></dd></div>
              {!q.correct && q.answer && <div className="fade-in flex gap-2" style={AFTER_SHAKE}><dt className="w-28 shrink-0 text-muted">Right answer</dt><dd className="font-bold" style={{ color: GOOD }}><RichText text={q.answer} block={false} /></dd></div>}
            </dl>
          )}
          {code && <p className="font-bold" style={{ color: code.passed === code.total ? GOOD : BAD }}>{code.passed} of {code.total} tests passed{code.error ? ` · ${code.error}` : ""}</p>}
          {q.misconception && <p className="rounded-lg bg-[#fff7ed] px-3 py-2 text-[13px] text-[#9a3412]">Likely mix-up: {q.misconception.replace(/_/g, " ")}</p>}
          {q.explanation && <p className={cn("text-sub", !q.correct && "fade-in")} style={q.correct ? undefined : AFTER_SHAKE}><RichText text={q.explanation} /></p>}
        </div>
      )}
    </li>
  );
}
