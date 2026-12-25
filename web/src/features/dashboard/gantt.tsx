"use client";

import { CalendarDays, Clock, FileText, GraduationCap } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { ChartTip, diamond } from "@/components/ui/chart-tip";
import Link from "next/link";
import { useEffect, useRef } from "react";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import { TONES, type Tone } from "@/lib/palette";
import type { GanttRow, ScheduleView } from "./types";

// sticky: the names stay in view while the chart scrolls sideways (above the bars and the now-line). --names is their
// column's width, narrower on a phone so that some hours still show beside them.
const LABEL = "sticky left-0 z-[1] flex w-(--names) shrink-0 items-center gap-2.5 px-3 min-w-0 bg-surface group-hover:bg-fill";
/** Least width of one hour (Day, as in the design) and of one day (Week). */
const HOUR_W = 88;
const DAY_W = 78;
const ICONS = { deadlines: FileText, exams: Clock, studyPlan: BuddyMark, personal: CalendarDays };
const GROUP_TONES = { deadlines: "violet", exams: "orange", studyPlan: "purple", personal: "teal" } as const;
const PLANNED = "border border-[#CFCFCF] bg-surface bar-dots";
const LEFT = "border border-line-strong bar-stripes";
/** Category-coloured versions of the "planned" and "left to do" patterns. */
const planned = (hex: string): React.CSSProperties => ({
  border: `1px solid ${hex}`, backgroundColor: `${hex}26`,
  backgroundImage: `radial-gradient(${hex}66 1.2px, transparent 1.3px)`, backgroundSize: "5px 5px",
});
const left = (hex: string): React.CSSProperties => ({ backgroundImage: `repeating-linear-gradient(90deg, ${hex}40 0 2px, transparent 2px 5px)` });
/** x position inside the time area, measured from the left of the whole chart. */
/** Bars grow in from the left, the top row first, about 110 ms apart (capped so a long list still settles quickly). */
const stagger = (row: number) => ({ "--d": `${Math.min(row, 10) * 110}ms` }) as React.CSSProperties;
const timeX = (at: number) => `calc(var(--names) + (100% - var(--names)) * ${at / 100})`;

function RowLabel({ icon: Icon, tone, title, subtitle }: { icon: React.ElementType; tone: Tone; title: string; subtitle: string }) {
  return (
    <span className={LABEL}>
      <span className={cn("grid size-7 shrink-0 place-items-center rounded-lg max-sm:hidden", TONES[tone].soft, TONES[tone].ink)}>
        <Icon aria-hidden className="size-3.5" />
      </span>
      <span className="flex min-w-0 flex-col">
        <b className="truncate text-[13px] leading-tight" title={title}>{title}</b>
        <span className="truncate text-[12px] text-muted">{subtitle}</span>
      </span>
    </span>
  );
}

function Bar({ bar, tone, index, name, when }: { bar: NonNullable<GanttRow["bar"]>; tone: Tone; index: number; name: string; when: string }) {
  const { hex, bg } = TONES[tone];
  return (
    <span data-tip={name} data-sub={when} data-colour={hex}
      className={cn("grow-x absolute top-4 flex h-[22px] overflow-hidden rounded-md hover:brightness-95",
        bar.clippedStart && "rounded-l-none", bar.openEnd && "rounded-r-none")}
      style={{ left: `${bar.from}%`, width: `${bar.to - bar.from}%`, ...(bar.progress ? left(hex) : planned(hex)), ...stagger(index) }}
    >
      {bar.progress > 0 && (
        <span className={cn("flex min-w-11 items-center justify-end rounded-md pr-[3px]", bg)} style={{ width: `${bar.progress}%` }}>
          <span className="rounded bg-surface px-[5px] text-[12px] leading-[14px] font-bold text-ink">{bar.progress}%</span>
        </span>
      )}
    </span>
  );
}

/** The Week chart's moments: a diamond at each time, named where the next one leaves room. */
function WeekMarks({ markers, days, hex, title, columns }: { markers: GanttRow["markers"]; days: number; hex: string; title: string; columns: ScheduleView["columns"] }) {
  const width = 100 / days; // positions are percentages of the week
  const sorted = [...markers].sort((a, b) => a.at - b.at);
  return sorted.map((m, i) => {
    const day = Math.min(days - 1, Math.floor(m.at / width));
    const minutes = Math.round((m.at / width - day) * 1440);
    const time = `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
    const kind = m.label === "assignment" || m.label === "project" ? "due" : m.label;
    const text = kind ? `${kind} ${time}` : time;
    const room = (sorted[i + 1]?.at ?? 100) - m.at;
    return <Diamond key={m.at} at={m.at} hex={hex} done={m.filled} label={room >= width * 0.7 ? text : ""} room={room}
      name={title} when={`${columns[day]?.top ?? ""} ${columns[day]?.bottom ?? ""} · ${text}${m.filled ? " · done" : ""}`} />;
  });
}

function Diamond({ at, hex, done, label, room, name, when }: { at: number; hex: string; done: boolean; label: string; room: number; name: string; when: string }) {
  return (
    <>
      <span data-tip={name} data-sub={when} data-colour={hex} className="absolute top-5 z-[1] size-3.5 rotate-45 rounded-[2px] hover:scale-125"
        style={{ left: `calc(${at}% - 7px)`, ...diamond(hex, done) }} />
      {label && (
        <span className="absolute top-[18px] truncate text-[12px] leading-[18px] font-bold text-ink" style={{ left: `calc(${at}% + 12px)`, maxWidth: `calc(${room}% - 22px)` }}>
          {label}
        </span>
      )}
    </>
  );
}

function Row({ row, group, index, columns }: { row: GanttRow; group: keyof typeof ICONS; index: number; columns?: ScheduleView["columns"] }) {
  const days = columns?.length;
  const tone = GROUP_TONES[group];
  const { hex } = TONES[tone];
  return (
    <li className="border-t border-fill">
      <Link href={row.href} className="group flex h-[54px] hover:bg-ink/[0.035] focus-visible:-outline-offset-2">
        <RowLabel icon={ICONS[group]} tone={tone} title={row.title} subtitle={row.subtitle} />
        <span className="sr-only">{row.summary}</span>
        <span aria-hidden className="relative flex-1">
          {/* in Week, a bar shorter than a day would only be a sliver behind its own diamond */}
          {row.bar && (!days || !row.markers.length || row.bar.to - row.bar.from >= 100 / days) && <Bar bar={row.bar} tone={tone} index={index} name={row.title} when={row.when ?? row.summary} />}
          {columns ? <WeekMarks markers={row.markers} days={columns.length} hex={hex} title={row.title} columns={columns} />
            : row.markers.map((m, i) => (
              <Diamond key={m.at} at={m.at} hex={hex} done={m.filled} label={m.label ?? ""} room={(row.markers[i + 1]?.at ?? 100) - m.at}
                name={row.title} when={row.when ?? row.summary} />
            ))}
        </span>
      </Link>
    </li>
  );
}

function Classes({ view, day }: { view: ScheduleView; day: boolean }) {
  const width = 100 / view.columns.length;
  return (
    <Link href={ROUTES.timeline} className="group flex min-h-[54px] border-t border-[#EDEDED] hover:bg-ink/[0.035] focus-visible:-outline-offset-2">
      <RowLabel icon={GraduationCap} tone="cyan" title="Classes" subtitle={view.classTotal} />
      {/* the Day tab: each class at its time */}
      {day && (
        <ul className="relative flex-1">
          {(view.sessions ?? []).map((s, i) => (
            <li key={`${s.title}-${i}`} data-tip={s.title} data-sub={s.time} data-colour={TONES.cyan.hex}
              className="absolute top-4 flex h-[22px] min-w-fit items-center overflow-hidden rounded-md px-0.5"
              style={{ left: `${s.from}%`, width: `${Math.max(2, s.to - s.from)}%`, ...planned(TONES.cyan.hex) }}>
              {/* "CHE201 · Lecture": the course code is never cut; a short bar widens to hold it. */}
              <span className="flex flex-1 rounded bg-surface px-1 text-[12px] font-bold whitespace-nowrap">
                <span>{s.title.split(" · ")[0]}</span>
                {s.title.includes(" · ") && <span className="w-0 grow truncate whitespace-pre"> · {s.title.split(" · ").slice(1).join(" · ")}</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
      {/* the Week tab: each day lists its classes by course and start time */}
      {!day && (
        <ul className="flex flex-1">
          {view.columns.map((c, i) => (
            <li key={c.bottom} className="flex min-w-0 flex-1 flex-col justify-center gap-1 px-1.5 py-2">
              {(view.sessions ?? []).filter((s) => Math.floor(s.from / width) === i).sort((a, b) => a.from - b.from).map((s, n) => {
                // positions are percentages of the week, so the part left of the column is the time of day
                const minutes = Math.round((s.from / width - i) * 1440);
                const time = `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
                return (
                  <span key={`${s.title}-${n}`} data-tip={s.title} data-sub={s.time ?? time} data-colour={TONES.cyan.hex} className="flex flex-wrap justify-between gap-x-1 rounded px-1 text-[12px] leading-5 whitespace-nowrap" style={planned(TONES.cyan.hex)}>
                    <span className="sr-only">{c.top} {c.bottom}: </span>
                    <b className="truncate rounded bg-surface px-1">{s.title.split(" · ")[0].split(" ")[0]}</b>
                    <span className="rounded bg-surface px-1 tabular-nums">{time}</span>
                  </span>
                );
              })}
            </li>
          ))}
        </ul>
      )}
    </Link>
  );
}

export function Gantt({ view, day, showNow }: { view: ScheduleView; day: boolean; showNow: boolean }) {
  // Row number down the whole chart (the classes row is first), for the bars' stagger.
  const firstRow = view.groups.map((_, i) => 1 + view.groups.slice(0, i).reduce((n, g) => n + g.rows.length, 0));
  // The chart is wider than its card: open it at the current time, or at the next item when none is in sight from
  // there (a day opened at night would otherwise show only empty hours).
  const chart = useRef<HTMLDivElement>(null);
  const now = showNow ? view.now.at : null;
  const starts = [
    ...(day ? (view.sessions ?? []).map((s) => s.from) : []),
    ...view.groups.flatMap((g) => g.rows.flatMap((r) => [...r.markers.map((m) => m.at), ...(r.bar ? [r.bar.from] : [])])),
  ].sort((a, b) => a - b);
  const next = starts.find((x) => x >= (now ?? 0)) ?? null;
  useEffect(() => {
    const el = chart.current;
    if (!el) return;
    const names = el.querySelector<HTMLElement>("[data-names]")?.offsetWidth ?? 0;
    const width = el.scrollWidth - names;
    const seen = el.clientWidth - names;
    const from = now !== null && (next === null || (next - now) / 100 * width < seen * 0.6) ? now : next;
    el.scrollLeft = from === null ? 0 : width * (from / 100) - seen / 3;
  }, [now, next, day, view.range]);
  return (
    <div ref={chart} tabIndex={0} role="region" aria-label="Schedule chart" className="flex flex-1 flex-col overflow-x-auto rounded-xl border border-[#EDEDED] [--names:150px] [scrollbar-color:#d6d6d6_transparent] [scrollbar-width:thin] sm:[--names:188px]">
      {/* Time keeps this much room however narrow the card is; the chart scrolls sideways instead. */}
      <div className="flex flex-1 flex-col" style={{ minWidth: `calc(var(--names) + ${view.columns.length * (day ? HOUR_W : DAY_W)}px)` }}>
        <div className="flex border-b border-[#EDEDED]">
          <span data-names className="sticky left-0 z-[1] flex w-(--names) shrink-0 items-end bg-surface px-3 pb-2 text-xs font-bold text-muted">{view.heading}</span>
          <span className="flex flex-1">
            {view.columns.map((c) => day ? (
              <span key={c.bottom} aria-current={c.current ? "time" : undefined}
                className={cn("min-w-0 flex-1 border-l border-[#F0F0F0] pt-3.5 pb-2.5 pl-2 text-sm whitespace-nowrap", c.current ? "bg-fill font-extrabold text-ink" : "font-semibold text-sub")}>
                {c.bottom}
              </span>
            ) : (
              <span key={c.bottom} aria-current={c.current ? "date" : undefined}
                className={cn("flex min-w-0 flex-1 flex-col items-center gap-0.5 py-2", c.current ? "rounded-t-[10px] bg-ink text-white" : "text-sub")}>
                <span className="text-[12px] font-semibold">{c.top}</span>
                <b className={cn("leading-none whitespace-nowrap", "text-[15px]")}>{c.bottom}</b>
              </span>
            ))}
          </span>
        </div>

        <div className="relative flex-1">
          <div aria-hidden className="absolute inset-y-0 right-0 left-(--names) flex">
            {view.columns.map((c, i) => (
              <span key={c.bottom} className={cn("flex-1", i > 0 && "border-l border-[#F0F0F0]", c.current && "bg-ink/[0.035]")}
                style={c.hatched ? { backgroundImage: "repeating-linear-gradient(135deg,rgba(0,0,0,0.025) 0 6px,transparent 6px 12px)" } : undefined} />
            ))}
          </div>
          <div className="relative">
            <Classes view={view} day={day} />
            {view.groups.map((group, gi) => (
              <div key={group.key}>
                <h3 className="flex h-[30px] items-center border-t border-[#EDEDED] bg-fill/60 text-xs font-extrabold">
                  <span className="sticky left-0 z-[1] flex h-full min-w-(--names) items-center gap-1.5 bg-[color-mix(in_srgb,var(--color-fill)_60%,var(--color-surface))] pr-2 pl-3 whitespace-nowrap">
                  <span aria-hidden className={cn("size-2 rounded-full", TONES[GROUP_TONES[group.key]].bg)} />
                  {group.label}
                  <span className="font-semibold text-muted">{group.rows.length}</span>
                  </span>
                </h3>
                {group.rows.length > 0 && (
                  <ul>{group.rows.map((row, ri) => <Row key={row.id} row={row} group={group.key} index={firstRow[gi] + ri} columns={day ? undefined : view.columns} />)}</ul>
                )}
              </div>
            ))}
          </div>
          {/* Week marks today by its dark header; a time line there would cross the chips */}
          {showNow && day && (
            <div aria-hidden className="now-marker absolute inset-y-0 w-0" style={{ left: timeX(view.now.at) }}>
              <span className="absolute inset-y-0 -ml-px w-0.5 bg-ink" />
              <span className="now-marker-pulse absolute -top-[9px] -translate-x-1/2 rounded-full bg-ink px-1.5 py-px text-[12px] font-extrabold whitespace-nowrap text-white">
                {view.now.label}
              </span>
            </div>
          )}
        </div>
      </div>
      <ChartTip />
    </div>
  );
}

export function GanttLegend() {
  const swatch = "h-2.5 w-[18px] rounded-[3px]";
  return (
    <ul aria-label="Legend" className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-sub">
      {([["Classes", "cyan"], ["Deadlines", "violet"], ["Exams", "orange"], ["Study plan", "purple"], ["Other events", "teal"]] as const).map(([label, tone]) => (
        <li key={label} className="flex items-center gap-1.5"><span aria-hidden className={cn("size-2.5 rounded-[3px]", TONES[tone].bg)} />{label}</li>
      ))}
      <li className="flex items-center gap-1.5"><span aria-hidden className={cn(swatch, "bg-text")} />Done</li>
      <li className="flex items-center gap-1.5"><span aria-hidden className={cn(swatch, LEFT)} />Left to do</li>
      <li className="flex items-center gap-1.5"><span aria-hidden className={cn(swatch, PLANNED)} />Planned</li>
      <li className="flex items-center gap-1.5"><span aria-hidden className="size-[9px] rotate-45 rounded-[1px] bg-ink" />Due or exam</li>
    </ul>
  );
}
