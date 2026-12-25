import Link from "next/link";
import { CalendarDays, Check, Clock } from "lucide-react";
import { CountUp } from "@/components/ui/count-up";
import { tealTicks, TickRing } from "@/components/ui/progress";
import { useApi } from "@/hooks/use-api";
import type { ExamDetail } from "@/features/workbook/types";
import { cn } from "@/lib/cn";
import { DEMO_NOW, ROUTES } from "@/lib/constants";
import { AcademicCard, daysUntil } from "./academic-card";
import { Panel, Track } from "./panel";
import { QuizChart } from "./quiz-chart";
import type { ProgressData } from "./types";

const GAPS = `${ROUTES.progress}?tab=gaps`;
const WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : word.endsWith("z") ? "zes" : "s"}`;

function Skills({ rows, color, empty }: { rows: { name: string; value: number; note: string }[]; color?: string; empty: string }) {
  if (!rows.length) return <p className="text-sm text-muted">{empty}</p>;
  return (
    <ul className="divide-y divide-fill">
      {rows.map((r) => (
        <li key={r.name} title={r.note} className="grid grid-cols-[minmax(0,150px)_minmax(0,1fr)_2.75rem] items-center gap-3 py-2.5 text-[13px]">
          <b className="text-ink">{r.name}</b>
          <Track value={r.value} label={r.name} color={color} />
          <b className="text-right text-ink tabular-nums"><CountUp value={r.value} suffix="%" /></b>
        </li>
      ))}
    </ul>
  );
}

function Tile({ title, value, unit, note, children }: {
  title: string; value: React.ReactNode; unit: string; note: string; children: React.ReactNode;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5 rounded-xl border border-hover p-4">
      <h3 className="text-[13px] text-sub">{title}</h3>
      <p className="text-[28px] leading-none font-extrabold tracking-[-0.02em] text-ink tabular-nums">
        {value}<span className="ml-1.5 text-[13px] font-normal text-muted">{unit}</span>
      </p>
      <p className="min-h-9 text-xs text-muted">{note}</p>
      <div className="mt-auto flex h-32 items-end">{children}</div>
    </div>
  );
}

/** The design's three-quarter ring of ticks, open at the bottom where the note sits. */
function Dial({ value, label, note, children }: { value: number; label: string; note: string | null; children: React.ReactNode }) {
  const filled = Math.round((Math.max(0, Math.min(100, value)) / 100) * 48);
  return (
    <div role="progressbar" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}>
      <TickRing tick={tealTicks(filled)} className="w-[200px]"
        foot={note && <span className="rounded-full bg-teal-soft px-2.5 py-1 text-xs font-bold whitespace-nowrap text-teal-ink">{note}</span>}>
        {children}
      </TickRing>
    </div>
  );
}

/** Seven weekday bars; the highest is dark. */
function WeekBars({ values, max, label }: { values: number[]; max: number; label: string }) {
  const top = Math.max(...values);
  return (
    <div role="img" aria-label={`${label}: ${values.map((v, i) => `${WEEK[i]} ${v}`).join(", ")}`} className="flex h-full w-full justify-between gap-2">
      {values.map((v, i) => (
        <span key={i} className="flex min-w-0 flex-1 flex-col items-center justify-end gap-1.5">
          <span className="flex w-full flex-1 items-end justify-center">
            <span className={cn("min-h-1 w-2.5 rounded-full", v && v === top ? "bg-[#4f53c0]" : "bg-[#d6d7f7]")} style={{ height: `${(v / max) * 100}%` }} />
          </span>
          <span className="text-[11px] text-muted">{WEEK[i][0]}</span>
        </span>
      ))}
    </div>
  );
}

export function PerformanceTab({ data }: { data: ProgressData }) {
  const { plan, study, quiz, streak, courses, readiness, curriculum, assignments, formats, cpi } = data;
  const exams = useApi<ExamDetail[]>("/api/workbook/exams");
  const nextExam = exams.data?.[0];

  // Study days: the last 14, ending today.
  const today = streak.last.at(-1);
  const studied = streak.last.filter(Boolean).length;
  const best = streak.last.reduce((a, on) => ({ run: on ? a.run + 1 : 0, best: Math.max(a.best, on ? a.run + 1 : 0) }), { run: 0, best: 0 }).best;
  // how often each weekday was a study day in those two weeks (Mon first)
  const todayIndex = (DEMO_NOW.getDay() + 6) % 7;
  const byWeekday = WEEK.map((_, d) => streak.last.filter((on, i) => on && (todayIndex - (streak.last.length - 1 - i) + 70) % 7 === d).length);

  const pace = plan.total ? Math.round((plan.done / plan.total) * 100) : 0;
  const hours = (m: number) => `${Math.round((m / 60) * 10) / 10} h`;
  const strengths = data.strengths.map((s) => ({ name: s.title, note: s.detail, value: s.value }));
  const gaps = data.needsWork.map((g) => ({ name: g.name, note: g.note, value: g.have }));
  const weakest = quiz.points.length ? quiz.points.reduce((a, p) => (p.mine < a.mine ? p : a)) : null;
  const hasGoal = readiness.target !== "No goal set";

  const actions = [
    ...data.next.map((b) => ({ title: b.title, note: `Study block, ${b.at}`, href: ROUTES.timeline })),
    weakest
      ? { title: `Practise ${weakest.topic} again`, note: `Your lowest recent quiz, ${weakest.mine} / 10`, href: `${ROUTES.workbook}?tab=quizzes` }
      : { title: "Take your first quiz", note: "Your results show your skill level", href: `${ROUTES.workbook}?tab=quizzes` },
  ];

  const facts = [
    { Icon: Check, tone: "bg-teal-soft text-teal-ink", value: plural(courses.length, "course"), note: "this semester" },
    { Icon: Clock, tone: "bg-[#fcf1e1] text-[#946012]", value: plural(quiz.points.length, "quiz"), note: "scored" },
    ...(nextExam ? [{ Icon: CalendarDays, tone: "bg-[#ecedfb] text-[#4f53c0]", value: plural(daysUntil(nextExam.at), "day"), note: "to next exam" }] : []),
  ];

  return (
    <>
      <Panel id="overall-heading" title="Overall" aside={data.semester ? `Sem ${data.semester}` : undefined} href={GAPS}>
        <div className="grid min-w-0 items-center gap-6 lg:grid-cols-[210px_minmax(0,1fr)] xl:grid-cols-[210px_minmax(0,1fr)_320px]">
          <Dial value={readiness.value} label="Goal readiness" note={cpi === null ? null : `${cpi.toFixed(1)} CPI`}>
            <b className="block text-[34px] leading-none font-extrabold text-ink tabular-nums">{hasGoal ? <CountUp value={readiness.value} suffix="%" /> : "—"}</b>
            <span className="mt-1.5 block text-xs text-muted">goal readiness</span>
          </Dial>
          <div className="min-w-0">
            <p className="text-2xl leading-tight font-extrabold tracking-[-0.015em] text-balance text-ink">
              {plan.total ? `You’ve done ${hours(plan.done)} of ${hours(plan.total)} planned study so far.` : "There is no planned study to do yet."}
            </p>
            <p className="mt-2 text-[13px] text-sub">{readiness.target}</p>
            <ul className="mt-4 flex flex-wrap gap-x-5 gap-y-3">
              {facts.map(({ Icon, tone, value, note }) => (
                <li key={note} className="flex items-center gap-2.5">
                  <span aria-hidden className={cn("grid size-8 place-items-center rounded-lg", tone)}><Icon className="size-4" /></span>
                  <span className="leading-tight"><b className="block text-sm text-ink">{value}</b><span className="text-xs text-muted">{note}</span></span>
                </li>
              ))}
            </ul>
          </div>
          <div className="min-w-0 border-hover lg:col-span-2 xl:col-span-1 xl:border-l xl:pl-6">
            <h3 className="flex items-center gap-2 text-sm font-bold text-ink">Do next
              <span className="rounded-full bg-fill px-2 py-px text-xs text-sub">{actions.length}</span></h3>
            <ul className="divide-y divide-fill">
              {actions.map((a) => (
                <li key={a.title} className="flex items-center gap-3 py-2.5">
                  <span className="mr-auto min-w-0">
                    <b className="block text-[13px] text-ink">{a.title}</b>
                    <span className="line-clamp-2 text-xs text-muted">{a.note}</span>
                  </span>
                  <Link href={a.href} aria-label={`Start: ${a.title}`} className="rounded-full bg-[#ecf0fe] px-3 py-1 text-xs font-bold text-[#2b4fd0] hover:bg-[#dde4fd]">Start</Link>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </Panel>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Panel id="strengths-heading" title="Strengths" aside="from your graded answers" href={GAPS}>
          <Skills rows={strengths} empty="There are no graded answers yet. Take a quiz and your best topics show here." />
        </Panel>
        <Panel id="needs-heading" title="Needs work" aside="share of the target level reached" href={GAPS}>
          <Skills rows={gaps} color="#ee9b50" empty="No skill gaps listed right now." />
        </Panel>
      </div>

      <Panel id="habits-heading" title="Study habits" aside={study.hours ? `${plural(study.hours, "hour")} this week` : "no study time this week"} href={ROUTES.timeline}>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Tile title="This week" value={study.hours} unit="hours" note={`${study.delta > 0 ? "+" : ""}${study.delta} h on last week`}>
            <WeekBars values={study.days.map((d) => d.hours)} max={Math.max(0.1, ...study.days.map((d) => d.hours))} label="Hours by day" />
          </Tile>
          <Tile title="Study days" value={Math.round((studied / 2) * 10) / 10} unit="per week" note={`${studied} of the last ${streak.last.length} days`}>
            <WeekBars values={byWeekday} max={2} label="Study days by weekday, last two weeks" />
          </Tile>
          <Tile title="Plan completed" value={plan.total ? <CountUp value={pace} /> : "—"} unit={plan.total ? "%" : ""}
            note={plan.total ? "of the study time planned so far" : "No planned study yet"}>
            <div className="w-full">
              <div role="progressbar" aria-label="Planned study completed" aria-valuenow={pace} aria-valuemin={0} aria-valuemax={100} className="w-full">
              <TickRing tick={tealTicks(Math.round((pace / 100) * 48))} className="w-[150px]">
                <b className="text-lg text-ink tabular-nums">{hours(plan.done)} / {hours(plan.total)}</b>
              </TickRing>
              </div>
            </div>
          </Tile>
          <Tile title="Mastery" value={curriculum.value ?? "—"} unit={curriculum.value === null ? "" : "%"}
            note={curriculum.value === null ? "Take a quiz to see your level" : `average over ${plural(curriculum.skills, "tested skill")}`}>
            <div aria-hidden className="grid w-full grid-cols-[repeat(20,minmax(0,1fr))] gap-[3px]">
              {Array.from({ length: 100 }, (_, i) => (
                <span key={i} className={cn("aspect-square rounded-[2px]", i < (curriculum.value ?? 0) ? "bg-[#7479dd]" : "bg-[#ecedfb]")} />
              ))}
            </div>
          </Tile>
        </div>
      </Panel>

      <Panel id="streak-heading" title="Streak" aside={today ? "today is counted" : "a finished study block today counts"} href={ROUTES.timeline}
        actions={<Link href={ROUTES.timeline} className="rounded-full bg-hover px-3.5 py-1.5 text-xs font-bold text-ink hover:bg-line-strong">{today ? "Open timeline" : "Study today"}</Link>}>
        <div className="flex flex-wrap items-center gap-x-8 gap-y-3">
          <p className="flex items-baseline gap-4">
            <span><b className="text-[32px] leading-none font-extrabold text-ink">{streak.days}</b> <span className="text-xs text-muted">days now</span></span>
            <span><b className="text-[26px] leading-none font-extrabold text-disabled">{best}</b> <span className="text-xs text-muted">best</span></span>
          </p>
          <div className="min-w-[260px] flex-1">
            <div role="img" aria-label={`Studied on ${studied} of the last ${streak.last.length} days. Today ${today ? "studied" : "not studied yet"}.`} className="flex gap-1.5">
              {streak.last.map((on, i) => (
                <span key={i} className={cn("h-5 min-w-0 flex-1 rounded-[5px]", on ? "bg-pink" : i === streak.last.length - 1 ? "border border-dashed border-pink" : "bg-pink-soft")} />
              ))}
            </div>
            <p className="mt-1 flex justify-between text-[11px] text-muted"><span>{streak.last.length - 1} days ago</span><span>Today</span></p>
          </div>
        </div>
      </Panel>

      <AcademicCard courses={courses} exams={exams} />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1fr)]">
        <QuizChart quiz={quiz} />
        <Panel id="assignment-heading" title="Assignments" aside={assignments.total ? `${assignments.done} of ${assignments.total} done` : "none yet"} href={`${ROUTES.workbook}?tab=assignments`}>
          {assignments.total ? (
            <>
              <dl className="flex gap-8">
                {([["Submitted early", assignments.earlyAverage, "text-ink"], ["Other", assignments.otherAverage, "text-disabled"]] as const).map(([k, v, tone]) => (
                  <div key={k}>
                    <dt className="text-xs text-muted">{k}</dt>
                    <dd className={cn("text-[28px] font-extrabold tabular-nums", tone)}>{v === null ? "—" : (v / 10).toFixed(1)}<span className="ml-1 text-xs font-normal text-muted">avg / 10</span></dd>
                  </div>
                ))}
              </dl>
              <ul className="divide-y divide-fill">
                {([["On time", assignments.onTime], ["Early", assignments.early]] as const).map(([k, n]) => {
                  const pct = assignments.done ? Math.round((n / assignments.done) * 100) : 0;
                  return (
                    <li key={k} className="grid grid-cols-[90px_minmax(0,1fr)_2.75rem] items-center gap-3 py-2.5 text-[13px]">
                      <span><b className="block text-ink">{k}</b><span className="text-xs text-muted">{n} of {assignments.done}</span></span>
                      <Track value={pct} label={k} color="#5cc8c2" />
                      <b className="text-right tabular-nums">{assignments.done ? `${pct}%` : "—"}</b>
                    </li>
                  );
                })}
              </ul>
            </>
          ) : <p className="text-sm text-muted">Add assignments on the Workbook and their on-time rate and scores show here.</p>}
        </Panel>
        <Panel id="format-heading" title="Formats" aside="accuracy by question type" href={`${ROUTES.workbook}?tab=quizzes`}>
          {formats.length ? (
            <ul className="flex min-h-44 flex-1 items-stretch justify-around gap-2">
              {formats.map((f) => (
                <li key={f.format} title={`${f.answered} answered`} className="flex min-w-0 flex-1 flex-col items-center justify-end gap-2">
                  <span className="flex w-full flex-1 flex-col items-center justify-end gap-1.5">
                    <b className="text-xs text-[#4f53c0] tabular-nums">{f.accuracy}%</b>
                    <span aria-hidden className={cn("min-h-1 w-6 rounded-lg", f.accuracy === Math.max(...formats.map((x) => x.accuracy)) ? "bg-[#4f53c0]" : "bg-[#d6d7f7]")} style={{ height: `${f.accuracy * 0.8}%` }} />
                  </span>
                  <span className="max-w-full text-center text-[11px] text-muted">{f.label}</span>
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-muted">Accuracy by question format shows after your first quiz.</p>}
        </Panel>
      </div>
    </>
  );
}
