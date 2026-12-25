"use client";

import { BookOpenCheck, CalendarCheck, CheckCircle2, CircleDot, Circle, Clock, Flame, HelpCircle, type LucideIcon } from "lucide-react";
import { Card } from "@/components/ui/card";
import { CountUp } from "@/components/ui/count-up";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import { courseColourOf } from "@/lib/palette";
import type { PeriodData, PeriodKind } from "./types";

const hrs = (minutes: number) => (minutes >= 60 ? `${Math.round((minutes / 60) * 10) / 10} h` : `${Math.round(minutes)} min`);
/** One hue for study time, light to dark; orange for quiz scores; teal for finished and goals. */
const INDIGO = "#4f53c0";
const ORANGE = "#d9822b";
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** PROG-002: Month, Year and Overall, each with its own view of the same stored records. */
export function PeriodView({ period }: { period: PeriodKind }) {
  const { data, error, retry } = useApi<PeriodData>(`/api/progress?period=${period}`);
  if (error) return <ErrorState message={error} onRetry={retry} />;
  if (!data) return <LoadingState label={`Loading your ${period === "overall" ? "overall progress" : period}`} />;
  return (
    <div className="rise animate-none! grid grid-cols-[minmax(0,1fr)] gap-5">
      <Headline data={data} />
      {data.month && <MonthView data={data} month={data.month} />}
      {data.year && <YearView year={data.year} />}
      {data.overall && <OverallView overall={data.overall} />}
      <ByCourse data={data} />
    </div>
  );
}

function Stat({ label, value, note, Icon }: { label: string; value: React.ReactNode; note?: string; Icon: LucideIcon }) {
  return (
    <div className="flex min-w-0 flex-col gap-1 rounded-2xl border border-line bg-surface p-4">
      <span className="flex items-center gap-2 text-[13px] text-sub">
        <span aria-hidden className="grid size-7 place-items-center rounded-lg bg-[#ecedfb] text-[#4f53c0]"><Icon className="size-4" /></span>{label}
      </span>
      <span className="mt-1 text-[28px] leading-none font-extrabold text-ink tabular-nums">{value}</span>
      {note && <span className="text-xs text-muted">{note}</span>}
    </div>
  );
}

function Headline({ data }: { data: PeriodData }) {
  const { study, quizzes, work } = data;
  return (
    <section aria-label={`${data.label} at a glance`} className="grid gap-3">
      <h2 className="text-[13px] font-bold tracking-wider text-muted uppercase">{data.label}</h2>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        {data.period === "month"
          ? <Stat Icon={Clock} label="Planned" value={hrs(study.plannedMinutes)} note={`${hrs(study.minutes)} studied · ${study.daysStudied} day${study.daysStudied === 1 ? "" : "s"}`} />
          : <Stat Icon={Clock} label="Studied" value={hrs(study.minutes)} note={`${study.daysStudied} day${study.daysStudied === 1 ? "" : "s"} with study`} />}
        <Stat Icon={Flame} label="Streak" value={`${study.streak} d`} note={`Best ${study.bestStreak} days in a row`} />
        <Stat Icon={CalendarCheck} label="Study blocks" value={study.blocksDone} note={`${study.blocksCreated} planned · ${study.blocksMissed ? `${study.blocksMissed} missed` : "none missed"}`} />
        <Stat Icon={HelpCircle} label="Quizzes" value={quizzes.count} note={quizzes.average !== null ? `Average ${quizzes.average.toFixed(1)} / 10` : "No results yet"} />
        <Stat Icon={BookOpenCheck} label="Workbook" value={work.assignments} note={`assignments · ${work.notes} notes · ${work.other} other`} />
      </div>
    </section>
  );
}

/** Vertical bars with the value above each and the label below. */
function Columns({ rows, label, height = 160 }: { label: string; height?: number;
  rows: { key: string; label: string; value: number; text: string; color: string; title?: string }[] }) {
  const max = Math.max(...rows.map((r) => r.value), 1);
  return (
    <div role="img" aria-label={`${label}: ${rows.map((r) => `${r.label} ${r.text || "none"}`).join(", ")}`} className="flex items-stretch gap-2 overflow-x-auto" style={{ height }}>
      {rows.map((r) => (
        <span key={r.key} title={r.title ?? `${r.label}: ${r.text || "none"}`} className="flex min-w-8 flex-1 flex-col items-center gap-1.5">
          <span className="flex w-full flex-1 flex-col items-center justify-end gap-1">
            <b className="text-[11px] whitespace-nowrap text-sub tabular-nums">{r.text}</b>
            <span className="w-full max-w-7 rounded-t-[4px]" style={{ height: `${(r.value / max) * 82}%`, minHeight: 2, background: r.value ? r.color : "#e9e9e9" }} />
          </span>
          <span className="text-[11px] whitespace-nowrap text-muted">{r.label}</span>
        </span>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ month: heatmap + weekly totals */

const SHADES = ["bg-[#e0e1f8]", "bg-[#b4b6ee]", "bg-[#7479dd] text-white", "bg-[#3c3f9e] text-white"];
function shade(minutes: number, max: number) {
  if (!minutes) return "bg-fill";
  const r = minutes / Math.max(1, max);
  return SHADES[r > 0.75 ? 3 : r > 0.45 ? 2 : r > 0.2 ? 1 : 0];
}

function MonthView({ data, month }: { data: PeriodData; month: NonNullable<PeriodData["month"]> }) {
  const max = Math.max(...month.days.map((d) => d.minutes), 1);
  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
      <Card className="grid gap-3 p-5">
        <h3 className="font-bold text-ink">Study days in {data.label.split(" ")[0]}</h3>
        <div role="grid" aria-label="Planned study minutes per day" className="grid grid-cols-7 gap-1.5">
          {WEEKDAYS.map((d) => <span key={d} role="columnheader" className="pb-1 text-center text-[12px] font-bold text-muted">{d}</span>)}
          {Array.from({ length: month.firstWeekday }, (_, i) => <span key={`pad${i}`} aria-hidden />)}
          {month.days.map((d) => (
            <span key={d.date} role="gridcell" aria-label={`${d.date}: ${d.minutes ? hrs(d.minutes) : "nothing planned"}${d.quizzes ? `, ${d.quizzes} quiz` : ""}`}
              title={`${d.day}: ${d.minutes ? hrs(d.minutes) : "nothing planned"}`}
              className={cn("relative grid aspect-square place-items-center rounded-lg text-xs font-bold", shade(d.minutes, max))}>
              {d.day}
              {d.quizzes > 0 && <span aria-hidden className="absolute right-1 bottom-1 size-2 rounded-full bg-orange ring-1 ring-white" />}
            </span>
          ))}
        </div>
        <p className="flex flex-wrap items-center gap-3 text-[12px] text-muted">
          <span className="flex items-center gap-1">Less {["bg-fill", ...SHADES].map((c) => <span key={c} className={cn("size-3 rounded", c)} />)} More</span>
          <span className="flex items-center gap-1"><span className="size-2 rounded-full bg-orange" />Quiz taken</span>
        </p>
      </Card>
      <Card className="grid content-start gap-3 p-5">
        <h3 className="font-bold text-ink">Week by week</h3>
        <Columns label="Days a week with study planned toward a goal or skill" height={220}
          rows={month.weeks.map((w) => ({ key: w.label, label: w.label, value: w.days, text: w.days ? `${w.days} d` : "", color: INDIGO }))} />
        <p className="text-xs text-muted">Days with a planned block toward a goal or skill, for each week of the month.</p>
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ year: monthly bars + quiz line */

function YearView({ year }: { year: NonNullable<PeriodData["year"]> }) {
  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
      <div className="grid content-start gap-4">
        <Card className="grid gap-3 p-5">
          <h3 className="font-bold text-ink">Study time by month</h3>
          <Columns label="Study time by month" height={200}
            rows={year.months.map((m) => ({ key: m.key, label: m.label, value: m.minutes, text: m.minutes ? hrs(m.minutes) : "", color: INDIGO }))} />
        </Card>
        <Card className="grid gap-3 p-5">
          <h3 className="font-bold text-ink">Quiz average by month <span className="text-[13px] font-normal text-muted">(out of 10)</span></h3>
          <Columns label="Quiz average by month, out of 10" height={160}
            rows={year.months.map((m) => ({ key: m.key, label: m.label, value: m.quizAverage ?? 0, text: m.quizAverage === null ? "" : m.quizAverage.toFixed(1), color: ORANGE,
              title: `${m.label}: ${m.quizzes} quiz${m.quizzes === 1 ? "" : "zes"}` }))} />
        </Card>
      </div>
      <Card className="p-5">
        <h3 className="mb-2 font-bold text-ink">The year so far</h3>
        <table className="w-full text-sm">
          <thead><tr className="text-left text-xs text-muted"><th className="py-1.5 font-normal">Month</th><th className="font-normal">Days studied</th><th className="font-normal">Quizzes</th><th className="text-right font-normal">Plan done</th></tr></thead>
          <tbody className="divide-y divide-fill">
            {year.months.filter((m) => !m.future).reverse().map((m) => (
              <tr key={m.key}>
                <td className="py-1.5 font-bold text-ink">{m.label}</td>
                <td className="tabular-nums">{m.days || "—"}</td>
                <td className="tabular-nums">{m.quizzes ? `${m.quizzes} · ${m.quizAverage?.toFixed(1)}` : "—"}</td>
                <td className="text-right tabular-nums">{m.completion === null ? "—" : `${m.completion}%`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ overall: the degree */

function OverallView({ overall }: { overall: NonNullable<PeriodData["overall"]> }) {
  const { credits } = overall;
  const total = Math.max(1, credits.done + credits.current + credits.remaining);
  const share = (n: number) => (n / total) * 100;
  const parts = [
    { label: "credits done", value: credits.done, color: "#3fa89b" },
    { label: "this term", value: credits.current, color: "#7479dd" },
    { label: "still to come", value: credits.remaining, color: "#e9e9e9" },
  ];
  const ring = `conic-gradient(${parts.map((p, i) => { const from = share(parts.slice(0, i).reduce((a, x) => a + x.value, 0)); return `${p.color} ${from}% ${from + share(p.value)}%`; }).join(", ")})`;
  const graded = overall.terms.filter((t) => t.spi !== null);
  return (
    <div className={cn("grid gap-4", !graded.length && "xl:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]")}>
      <Card className="grid content-start gap-4 p-5">
        <div className="flex flex-wrap items-baseline gap-3">
          <h3 className="mr-auto font-bold text-ink">{overall.programme || "Your degree"}{overall.semester ? ` · semester ${overall.semester}` : ""}</h3>
          {overall.cpi !== null && <span className="text-sm text-sub" title="Overall grade average (CPI)">Overall grade average (CPI) <b className="text-ink">{overall.cpi}</b></span>}
        </div>
        <div className="flex flex-wrap items-center gap-6">
          <div role="img" aria-label={parts.map((p) => `${p.value} ${p.label}`).join(", ")} className="grid size-40 shrink-0 place-items-center rounded-full" style={{ background: ring }}>
            <span className="grid size-28 place-content-center rounded-full bg-surface text-center">
              <b className="block text-[28px] leading-none font-extrabold text-ink tabular-nums"><CountUp value={Math.round(share(credits.done))} suffix="%" /></b>
              <span className="mt-1 text-xs text-muted">of the degree</span>
            </span>
          </div>
          <ul className="grid gap-2 text-sm text-sub">
            {parts.map((p) => (
              <li key={p.label} className="flex items-center gap-2"><span aria-hidden className="size-3 rounded" style={{ background: p.color }} /><b className="w-10 text-ink tabular-nums">{p.value}</b>{p.label}</li>
            ))}
          </ul>
        </div>
        <div className="grid gap-6 md:grid-cols-2">
          <div className="grid content-start gap-2">
            <h4 className="text-[13px] text-sub">Credits by term <span className="text-muted">(teal done, indigo now, pale planned)</span></h4>
            <Columns label="Credits by term" height={150}
              rows={overall.terms.map((t, i) => ({ key: `${t.term}${i}`, label: t.term === "earlier" ? "Earlier" : `T${i + 1}`, value: t.credits, text: String(t.credits),
                color: t.state === "done" ? "#3fa89b" : t.state === "now" ? "#7479dd" : "#cfd0f4", title: `${t.label}: ${t.credits} credits` }))} />
          </div>
          {graded.length > 0 && (
            <div className="grid content-start gap-2">
              <h4 className="text-[13px] text-sub">SPI by term <span className="text-muted">(out of 10)</span></h4>
              <Columns label="SPI by term" height={150}
                rows={graded.map((t) => ({ key: t.term, label: t.label.replace(/ 20(\d\d)$/, " ’$1"), value: t.spi!, text: String(t.spi), color: ORANGE }))} />
            </div>
          )}
        </div>
        <ol aria-label="Terms" className="grid gap-0">
          {overall.terms.map((t, i) => {
            const Icon = t.state === "done" ? CheckCircle2 : t.state === "now" ? CircleDot : Circle;
            return (
              <li key={`${t.term}${i}`} className="grid grid-cols-[1.5rem_minmax(0,1fr)_auto] items-start gap-3">
                <span className="flex h-full flex-col items-center">
                  <Icon aria-hidden className={cn("mt-0.5 size-5 shrink-0", t.state === "done" ? "text-teal" : t.state === "now" ? "text-[#4f53c0]" : "text-faint")} />
                  {i < overall.terms.length - 1 && <span aria-hidden className={cn("w-px flex-1", t.state === "done" ? "bg-teal" : "bg-line")} />}
                </span>
                <span className="min-w-0 pb-4">
                  <b className={cn("block text-sm", t.state === "planned" ? "text-sub" : "text-ink")}>{t.label}{t.state === "now" ? " · now" : ""}</b>
                  <span className="block text-xs text-muted">{t.courses} course{t.courses === 1 ? "" : "s"} · {t.credits} credits{t.studyMinutes ? ` · ${hrs(t.studyMinutes)} studied` : ""}</span>
                </span>
                <span title="Semester grade average (SPI)" className="pb-4 text-right text-xs text-muted">{t.spi !== null ? <>SPI <b className="text-ink">{t.spi}</b></> : t.state === "planned" ? "planned" : ""}</span>
              </li>
            );
          })}
        </ol>
      </Card>
      {!graded.length && <Card className="grid content-start gap-3 p-5">
        <h3 className="font-bold text-ink">Goals</h3>
        {overall.goals.length ? (
          <ul className="grid gap-3">
            {overall.goals.map((g, i) => (
              <li key={g.title} className="grid gap-1.5">
                <span className="flex items-baseline gap-2 text-sm"><b className="mr-auto text-ink">{g.title}</b><b className="tabular-nums"><CountUp value={g.progress} suffix="%" /></b></span>
                <span className="h-2.5 overflow-hidden rounded-full bg-fill"><span className="grow-x block h-full rounded-full bg-teal" style={{ width: `${g.progress}%`, "--d": `${i * 80}ms` } as React.CSSProperties} /></span>
                <span className="text-xs text-muted">{g.note}</span>
              </li>
            ))}
          </ul>
        ) : <p className="text-sm text-muted">No goal set yet.</p>}
        {overall.skills.length > 0 && (
          <ul className="grid gap-2 border-t border-fill pt-3">
            {overall.skills.map((k) => (
              <li key={k.name} className="grid grid-cols-[minmax(0,10rem)_1fr_3rem] items-center gap-3 text-sm">
                <span className="truncate">{k.name}</span>
                <span className="h-2 overflow-hidden rounded-full bg-fill"><span className="block h-full rounded-full bg-teal" style={{ width: `${k.value}%` }} /></span>
                <b className="text-right tabular-nums">{k.value}%</b>
              </li>
            ))}
          </ul>
        )}
        {overall.since && <p className="mt-2 text-xs text-muted">Study time recorded since {new Date(overall.since).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" })}.</p>}
      </Card>}
    </div>
  );
}

function ByCourse({ data }: { data: PeriodData }) {
  const rows = data.study.byCourse;
  if (!rows.length) return null;
  const max = Math.max(...rows.map((r) => r.minutes), 1);
  const total = rows.reduce((a, r) => a + r.minutes, 0) || 1;
  const codes = rows.map((r) => (r.code === "—" ? undefined : r.code));
  const colour = (code: string) => (code === "—" ? "#9a9bab" : courseColourOf(code, codes).hex);
  return (
    <Card className="p-5">
      <h3 className="mb-3 font-bold text-ink">Where the study time went</h3>
      <div aria-hidden className="mb-4 flex h-4 gap-0.5 overflow-hidden rounded-full">
        {rows.map((r) => <span key={r.code} title={`${r.code}: ${hrs(r.minutes)}`} style={{ width: `${(r.minutes / total) * 100}%`, background: colour(r.code) }} />)}
      </div>
      <ul className="grid gap-2.5 md:grid-cols-2 md:gap-x-8">
        {rows.map((r, i) => (
          <li key={r.code} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)_4rem] items-center gap-3 text-sm">
            <span className="min-w-0"><b className="block truncate text-ink">{r.code === "—" ? "Not tied to a course" : r.code}</b><span className="block truncate text-xs text-muted">{r.code === "—" ? "" : r.name}</span></span>
            <span className="h-2.5 overflow-hidden rounded-full bg-fill"><span className="grow-x block h-full rounded-full" style={{ width: `${(r.minutes / max) * 100}%`, background: colour(r.code), "--d": `${i * 60}ms` } as React.CSSProperties} /></span>
            <b className="text-right tabular-nums">{hrs(r.minutes)}</b>
          </li>
        ))}
      </ul>
    </Card>
  );
}
