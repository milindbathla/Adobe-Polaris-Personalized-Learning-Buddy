"use client";

import { ToggleLabel } from "@/components/ui/toggle-label";
import { Check, Dumbbell, Plus, SkipForward } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { InlineAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { ComingSoonButton } from "@/components/ui/coming-soon";
import { RichText } from "@/components/ui/rich-text";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError, requestKey } from "@/lib/api";
import { cn } from "@/lib/cn";
import { courseColourOf } from "@/lib/palette";
import type { PracticeQuestion, PracticeSet, PracticeSummary } from "@/server/backend/practice";
import { dropParam } from "../shared/async";
import { shortDate } from "../shared/format";
import { CardMenu, CountPill, Panel, tintOf } from "../shared/ui";

const RESULT_LABEL = { correct: "Got it", partial: "Partly", wrong: "Missed it", skipped: "Skipped" } as const;

/** D79: practice sets for this term's courses (and backlogs). Questions come from the course's question bank; the
 *  student answers, sees the answer, and marks how it went. Practice is tracked but never changes mastery. */
export function PracticeTab() {
  const params = useSearchParams();
  const { data, error, retry } = useApi<{ courses: string[]; sets: PracticeSummary[] }>("/api/practice");
  const [set, setSet] = useState<PracticeSet | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  const wanted = params.get("course");
  const block = params.get("block") ?? undefined;
  const auto = useRef(false);
  const [picking, setPicking] = useState(false);

  async function reopen(id: string) {
    setStarting(id);
    try {
      setSet(await api<PracticeSet>(`/api/practice/${encodeURIComponent(id)}`));
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "That practice set couldn’t be opened.");
    }
    setStarting(null);
  }

  async function start(code: string) {
    setStarting(code);
    try {
      setSet(await api<PracticeSet>("/api/practice", { method: "POST",
        body: JSON.stringify({ courseCode: code, requestKey: requestKey("ps"), blockEventId: block }) }));
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The practice set couldn’t be opened.");
    }
    setStarting(null);
  }

  // opened from a calendar practice block: start that course's set straight away
  useEffect(() => {
    if (!auto.current && wanted && data?.courses.includes(wanted)) {
      auto.current = true;
      void start(wanted).then(() => dropParam("course", "block"));
    }
  }, [wanted, data]); // eslint-disable-line react-hooks/exhaustive-deps

  if (error) return <ErrorState message={error} onRetry={retry} />;
  if (!data) return <LoadingState label="Loading practice" variant="cards" />;
  if (set) return <Runner initial={set} onClose={() => { setSet(null); retry(); }} />;

  // done counts skips too
  const isFinished = (s: PracticeSummary) => s.total > 0 && (s.done ?? s.answered) >= s.total;
  const open = data.sets.filter((s) => !isFinished(s));
  const done = data.sets.filter(isFinished);
  const showCourses = picking || !data.sets.length;

  return (
    <div className="fade-in grid gap-4">
      <InlineAlert tone="info" title="Practice doesn’t change your mastery">
        It’s for getting your hands dirty. Quizzes are what count towards your skill levels.
      </InlineAlert>
      {[{ title: "In progress", list: open, none: "No practice set is open." }, { title: "Completed", list: done, none: "Nothing completed yet." }].map((section, k) => (
        <Panel key={section.title} title={section.title} aside={`${section.list.length} practice ${section.list.length === 1 ? "set" : "sets"}`}
          action={
            <span className="flex items-center gap-2">
              <CountPill>{section.list.length}</CountPill>
              {k === 0 && <Button variant="accent" size="sm" aria-expanded={showCourses} onClick={() => setPicking(!picking)}><ToggleLabel open={showCourses}><Plus aria-hidden className="size-4" />New practice set</ToggleLabel></Button>}
            </span>
          }>
          {k === 0 && showCourses && (data.courses.length ? (
            <div role="group" aria-label="Start a practice set" className="mb-3.5 flex flex-wrap items-center gap-2 rounded-xl bg-page p-3">
              <span className="w-full text-xs text-muted">Pick a course. Questions come from its question bank.</span>
              {data.courses.map((c) => (
                <Button key={c} variant={c === wanted ? "primary" : "secondary"} disabled={!!starting} onClick={() => void start(c)}>
                  <Dumbbell aria-hidden className="size-4" />{starting === c ? "Opening…" : c}
                </Button>
              ))}
            </div>
          ) : <p className="pb-3 text-sm text-muted">No courses this term yet, so there’s nothing to practise.</p>)}
          {section.list.length ? (
            <ul className="grid gap-3.5 sm:grid-cols-2 xl:grid-cols-3">{section.list.map(card)}</ul>
          ) : <p className="px-1 py-2 text-sm text-muted">{section.none}</p>}
        </Panel>
      ))}
    </div>
  );

  function card(s: PracticeSummary) {
    const finished = isFinished(s);
    const ink = tintOf(courseColourOf(s.course_code, data!.courses)).line;
    const pct = s.total ? Math.round(((s.done ?? s.answered) / s.total) * 100) : 0;
    const name = `${s.course_code} practice from ${shortDate(s.started_at)}`;
    return (
      <li key={s.set_id} className="grid min-w-0 content-start gap-2.5 rounded-2xl border border-line bg-surface p-4 transition-shadow hover:shadow-[0_6px_18px_rgba(0,0,0,0.07)]">
        <span className="flex items-center gap-2">
          <span aria-hidden className="size-2.5 shrink-0 rounded-[3px]" style={{ background: ink }} />
          <b className="text-[13px] text-ink">{s.course_code}</b>
          {!finished && s.answered > 0 && <Chip tone="notice">In progress</Chip>}
          <CardMenu label={`Options for ${name}`} className="relative ml-auto" items={[{ label: "Rename" }, { label: "Assign color" }, { label: "Delete" }]} />
        </span>
        <b className="text-base text-ink">Practice · {shortDate(s.started_at)}</b>
        <span className="text-[13px] text-muted">
          {s.answered}/{s.total} answered{s.share_correct !== null && ` · ${Math.round(s.share_correct * 100)}% right`} · {Math.round((s.seconds || 0) / 60)} min
        </span>
        <span role="img" aria-label={`${pct}% done`} className="h-1.5 overflow-hidden rounded-full bg-fill">
          <span className="block h-full rounded-full" style={{ width: `${pct}%`, background: ink }} />
        </span>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant={finished ? "secondary" : "primary"} disabled={!!starting} onClick={() => void reopen(s.set_id)}
            aria-label={`${finished ? "Review answers of" : s.answered ? "Resume" : "Start"} ${name}`}>
            {starting === s.set_id ? "Opening…" : finished ? "Review answers" : s.answered ? "Resume" : "Start"}
          </Button>
          {finished
            ? <Button size="sm" variant="secondary" disabled={!!starting} onClick={() => void start(s.course_code)}>Practice again</Button>
            : <ComingSoonButton size="sm" variant="secondary">Reschedule</ComingSoonButton>}
        </div>
      </li>
    );
  }
}

function Runner({ initial, onClose }: { initial: PracticeSet; onClose: () => void }) {
  const [set, setSet] = useState(initial);
  const first = set.questions.findIndex((q) => q.result === null && !q.needs_self_grade);
  const [i, setI] = useState(Math.max(0, first === -1 ? set.questions.length - 1 : first));
  // typed text is kept per question, so moving between questions doesn't erase it
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const [pending, setPending] = useState(false);
  const shownAt = useRef(0);
  useEffect(() => { shownAt.current = performance.now(); }, [i]);
  const q = set.questions[i];
  const done = set.questions.every((x) => x.result !== null);
  const answer = drafts[q.seq] ?? "";
  const setAnswer = (text: string) => setDrafts((d) => ({ ...d, [q.seq]: text }));

  async function send(body: { answer?: string; result?: string }) {
    setPending(true);
    try {
      const seconds = Math.round((performance.now() - shownAt.current) / 1000);
      const r = await api<PracticeQuestion>(`/api/practice/${encodeURIComponent(set.set_id)}/answer`, {
        method: "POST", body: JSON.stringify({ seq: q.seq, ...body, ...(body.answer !== undefined ? { seconds } : {}) }) });
      setSet((s) => ({ ...s, questions: s.questions.map((x) => (x.seq === r.seq ? r : x)) }));
      if (r.result !== null && !r.needs_self_grade && body.result) next();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "That answer wasn’t saved.");
    }
    setPending(false);
  }
  function next() {
    if (i + 1 < set.questions.length) setI(i + 1);
  }
  async function finish() {
    setPending(true);
    try {
      const r = await api<{ answered: number; total: number; share_correct: number | null }>(
        `/api/practice/${encodeURIComponent(set.set_id)}/finish`, { method: "POST", body: "{}" });
      toast.success(`Practice saved: ${r.answered}/${r.total} answered${r.share_correct !== null ? `, ${Math.round(r.share_correct * 100)}% right` : ""}.`);
      onClose();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The practice set couldn’t be closed.");
      setPending(false);
    }
  }

  const revealed = q.your_answer !== null || q.result !== null;
  return (
    <section aria-label={`Practice set for ${set.course_code}`} className="grid gap-3 rounded-2xl border border-line bg-surface p-5">
      <div className="flex flex-wrap items-center gap-2">
        <b className="text-sm text-ink">Practice · {set.course_code}</b>
        <span className="text-xs text-muted">Question {i + 1} of {set.questions.length} · doesn’t change your mastery</span>
        <div role="group" aria-label="Questions" className="ml-auto flex">
          {set.questions.map((x, k) => (
            <button key={x.seq} type="button" onClick={() => setI(k)} aria-current={k === i ? "step" : undefined}
              aria-label={`Question ${k + 1}${x.result ? ", done" : ""}`} className="grid size-6 place-items-center rounded-full hover:bg-fill">
              <span aria-hidden className={cn("size-2.5 rounded-full", k === i ? "bg-text" : x.result ? "bg-faint" : "bg-hover")} />
            </button>
          ))}
        </div>
      </div>
      <RichText text={q.question} className="text-[15px] text-ink" />
      {!revealed ? (
        <>
          {q.grading === "auto" ? (
            <input aria-label="Your answer (a number)" inputMode="decimal" value={answer} onChange={(e) => setAnswer(e.target.value)}
              className="h-10 w-56 rounded-xl border border-line px-3 text-sm" placeholder="Your answer" />
          ) : (
            <textarea aria-label="Your answer" value={answer} onChange={(e) => setAnswer(e.target.value)} rows={5}
              className="rounded-xl border border-line p-3 text-sm" placeholder="Work it out here. You’ll compare with the answer next." />
          )}
          <div className="flex flex-wrap gap-2">
            <Button disabled={pending || !answer.trim()} onClick={() => void send({ answer })}>
              {q.grading === "auto" ? "Check" : "Show the answer"}
            </Button>
            <Button variant="secondary" disabled={pending} onClick={() => void send({ result: "skipped" })}>
              <SkipForward aria-hidden className="size-4" />Skip
            </Button>
          </div>
        </>
      ) : (
        <div className="grid gap-3">
          {q.your_answer && <div className="rounded-xl bg-fill p-3 text-sm"><b className="text-xs text-muted">Your answer</b><p className="whitespace-pre-line text-ink">{q.your_answer}</p></div>}
          {(q.answer || q.solution) ? (
            <div className="rounded-xl border border-line p-3 text-sm">
              <b className="text-xs text-muted">Answer</b>
              {q.answer && <RichText text={q.answer} className="text-ink" />}
              {q.solution && <RichText text={q.solution} className="mt-2 text-sub" />}
            </div>
          ) : <p className="text-sm text-muted">There’s no worked answer for this one yet. Judge it against your notes.</p>}
          {q.needs_self_grade ? (
            <div role="group" aria-label="How did it go?" className="flex flex-wrap gap-2">
              {(["correct", "partial", "wrong"] as const).map((r) => (
                <Button key={r} variant="secondary" disabled={pending} onClick={() => void send({ result: r })}>{RESULT_LABEL[r]}</Button>
              ))}
            </div>
          ) : (
            <p className="flex items-center gap-2 text-sm text-sub"><Check aria-hidden className="size-4" />{q.result ? RESULT_LABEL[q.result] : ""}</p>
          )}
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-2 border-t border-line pt-3">
        {i > 0 && <Button variant="secondary" className="mr-auto" onClick={() => setI(i - 1)}>Previous question</Button>}
        {revealed && !q.needs_self_grade && i + 1 < set.questions.length && <Button variant="secondary" onClick={next}>Next question</Button>}
        <Button variant={done ? "primary" : "secondary"} disabled={pending} onClick={() => void finish()}>
          {done ? "Finish practice" : "Finish now"}
        </Button>
      </div>
    </section>
  );
}
