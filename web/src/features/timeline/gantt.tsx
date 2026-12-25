import { CalendarDays, GraduationCap, Lightbulb } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ASSISTANT_NAME } from "@/lib/constants";
import { ScheduleNow } from "./schedule-now";
import { useApi } from "@/hooks/use-api";
import { useNow } from "@/hooks/use-now";
import { ChartTip, deep, diamond } from "@/components/ui/chart-tip";
import { cn } from "@/lib/cn";
import { courseColourOf, TONES } from "@/lib/palette";
import type { User } from "@/types/core";
import { dragBlock } from "./drag";
import { dayIndex, formatDay, MIN_OFFSET, percentAt, viewRange, weekOfTerm, type View, type ViewRange } from "./timeline-math";
import type { TimelineItem, TimelineResponse } from "./types";

/** The chart's groups, top to bottom, with the label on the narrow strip beside each. */
const GROUPS = [
  { id: "courses", band: "Academic", label: "Courses", Icon: GraduationCap },
  { id: "due", band: "Due", label: "Deadlines and exams", Icon: GraduationCap },
  { id: "goals", band: "Goals", label: "Goal-based skills", Icon: Lightbulb },
  { id: "events", band: "Events", label: "Events", Icon: CalendarDays },
] as const;
type Group = (typeof GROUPS)[number]["id"];
/** Closed groups by id, and closed goals as "goal:<id>". */
export type Closed = Record<string, boolean | undefined>;

const GROUP_HEIGHT = 30;
const ROW_HEIGHT = 46;
/** One line of stacked bars in a row that holds many. */
const LANE = 24;
/** How many periods the sideways scroll reaches ahead of the current one. */
const AHEAD: Record<View, number> = { day: 14, week: 52, month: 12, semester: 2, year: 1 };
/** Tests stand out: violet when the buddy scheduled it, coral for an exam the student added. */
const TEST_COLOURS = { agent: "#7c4dff", student: "#e4572e" } as const;
const NEUTRAL = "#5b5f66";
const GOAL_COLOURS = { long: "#2e9e6b", short: "#3b63fb", other: TONES.teal.hex } as const;
const GOAL_TERMS = { long: "Long-term goal", short: "Short-term goal", other: "Not under a current goal" } as const;
export const MIN_ZOOM = 0.4;
export const MAX_ZOOM = 4;

interface Row {
  id: string;
  group: Group;
  name: string;
  sub: string;
  pct?: string;
  colour: string;
  /** Items stacked as small bars in lanes, instead of one tall bar per item. */
  laned: boolean;
  items: TimelineItem[];
  /** A goal's row: its name heads it, and it carries the occupied and adaptive-plan markers. */
  goal?: { id: string; name: string };
  /** The goal is closed: only its heading shows. */
  folded?: boolean;
}

const isExam = (i: TimelineItem) => Boolean(i.test) || i.rowId === "due:quiz" || (i.type === "marker" && i.rowId.startsWith("course:"));

/** [start, end) in day indexes. */
function span(item: TimelineItem): [number, number] {
  const start = dayIndex(item.start);
  if (!item.end) return [start, start + 1];
  const end = dayIndex(item.end);
  return [start, item.type === "session" ? end : end + 1];
}

/** Where a session sits inside its day on the Week view: 8 am at the left edge, 6 pm at the right. */
function sessionSpan(item: TimelineItem): [number, number] {
  const [a, b] = span(item);
  const day = Math.floor(a);
  const from = Math.max(0, Math.min(0.85, ((a - day) * 24 - 8) / 10));
  return [day + from, day + from + Math.max(0.1, ((b - a) * 24) / 10)];
}

/** Views that show single sessions rather than whole bars. */
const bySession = (view: View) => view === "day" || view === "week";

/** The design's rows, made from the backend's rows and items. */
function chartRows(data: TimelineResponse, view: View, closed: Closed) {
  const week = bySession(view);
  const of = (rowId: string) => data.items.filter((i) => i.rowId === rowId);
  const course = data.items.filter((i) => i.rowId.startsWith("course:") && !isExam(i));
  const current = data.rows.filter((r) => r.group === "courses" && r.subtitle.includes("· current,"));
  const rows: Row[] = [
    { id: "all", group: "courses", name: "All classes", sub: current.map((r) => r.courseCode).join(", ") || "Your courses", pct: current.length ? String(current.length) : undefined, colour: NEUTRAL, laned: true,
      items: course.filter((i) => (week ? i.type === "session" : i.type !== "session")) },
    { id: "deadlines", group: "due", name: "Deadlines", sub: "Assignments and reports", colour: TONES.violet.hex, laned: true,
      items: data.items.filter((i) => i.rowId === "due:assignment") },
    { id: "exams", group: "due", name: "Exams", sub: "Quizzes and exams", colour: TONES.orange.hex, laned: true, items: data.items.filter(isExam) },
  ];

  // One row per goal: its skills' study blocks (Day and Week) or their bars (longer views), stacked together.
  const skills = data.rows.filter((r) => r.group === "skills");
  const known = new Set(data.goals.map((g) => g.id));
  // Onboarding stores a goal on study blocks as "G_onb_<goal id>" (onboarding/commit.py).
  const alias = new Map(data.goals.map((g) => [`G_onb_${g.id.replace(/[^A-Za-z0-9]+/g, "_")}`, g.id]));
  const goalOf = (r: { goalId?: string }) => alias.get(r.goalId ?? "") ?? r.goalId;
  const goals = [...data.goals, { id: "other", name: "Other study", term: "other" as const }].flatMap((goal): Row[] => {
    const mine = skills.filter((r) => (goal.id === "other" ? !known.has(goalOf(r) ?? "") : goalOf(r) === goal.id));
    if (!mine.length) return [];
    const items = mine.flatMap((r) => of(r.id).filter((i) => !isExam(i) && (week ? i.type === "session" : i.type !== "session"))
      .map((i) => (i.type === "topic" ? { ...i, label: r.name } : i)));
    const rated = mine.flatMap((r) => (r.progress === undefined ? [] : [r.progress]));
    return [{ id: `goal:${goal.id}`, group: "goals", name: "Goal-based skills", sub: GOAL_TERMS[goal.term],
      pct: rated.length ? `${Math.round(rated.reduce((a, b) => a + b, 0) / rated.length)}%` : undefined,
      colour: GOAL_COLOURS[goal.term], laned: true, items, goal: { id: goal.id, name: goal.name }, folded: closed[`goal:${goal.id}`] }];
  });

  const events = data.rows.filter((r) => r.group === "goalEvents" || (r.group === "personal" && r.id.startsWith("events:"))).flatMap((r): Row[] => {
    const items = of(r.id).filter((i) => !isExam(i) && (week || i.type !== "session"));
    return items.length ? [{ id: r.id, group: "events", name: r.name, sub: r.subtitle, colour: TONES.teal.hex, laned: false, items }] : [];
  });
  return [...rows, ...goals, ...events].filter((r) => !closed[r.group]);
}

/** Every period the chart can scroll to, and the columns that cover them. */
function timeline(view: View, now: Date) {
  const units: (ViewRange & { offset: number })[] = [];
  for (let offset = MIN_OFFSET[view]; offset <= AHEAD[view]; offset++) units.push({ ...viewRange(view, offset, now), offset });
  const byStart = new Map(units.flatMap((u) => u.columns.map((c) => [c.start, c] as const)));
  const starts = [...byStart.keys()].sort((a, b) => a - b);
  const end = units.at(-1)!.end;
  const columns = starts.map((start, i) => {
    let { label, sub } = byStart.get(start)!;
    if (view === "month") [label, sub] = [`Wk ${weekOfTerm(start)}`, `${formatDay(start)} to ${formatDay(start + 6)}`];
    if (view === "semester") label = `Wk ${weekOfTerm(start)}`;
    return { start, end: starts[i + 1] ?? end, label, sub };
  });
  return { units, columns, start: starts[0], end };
}

/** Pixels per day: the period on screen fills the width, but columns never get narrower than they can be read. */
const dayWidth = (view: View, width: number) => ({
  day: Math.max(1200, width * 2), week: Math.max(118, width / 7), month: Math.max(150 / 7, width / 35),
  semester: Math.max(96 / 7, width / 112), year: Math.max(150 / 30.4, width / 365),
})[view];

/** Days marked as not studying, as [start, end) day indexes. */
export interface Block { from: number; to: number }

export function Gantt({ data, at, closed, selected, zoom, onZoom, blocks, editing, onToggleDays, onMove, onSwap, onVisible, onToggleGroup, onSelect }: {
  data: TimelineResponse;
  /** The view, and the period to scroll to. A new `n` scrolls there again. */
  at: { view: View; offset: number; n: number };
  closed: Closed;
  selected: string | null;
  zoom: number;
  /** Multiplies the zoom (pinch and Ctrl + scroll). */
  onZoom: (factor: number) => void;
  blocks: Block[];
  /** Edit mode: clicking a column marks its days as not studying, or takes the mark back. */
  editing: boolean;
  onToggleDays: (days: number[]) => void;
  /** A study block dragged to another day, or onto another block. */
  onMove: (item: TimelineItem, day: number) => void;
  onSwap: (a: TimelineItem, b: TimelineItem) => void;
  /** The period now in the middle of the chart. */
  onVisible: (offset: number) => void;
  onToggleGroup: (group: string) => void;
  onSelect: (id: string) => void;
}) {
  const { view } = at;
  const clock = useNow();
  const now = dayIndex(clock);
  const today = Math.floor(now);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- rebuilt per day, not on every clock tick
  const line = useMemo(() => timeline(view, clock), [view, today]);

  const scroller = useRef<HTMLDivElement>(null);
  const side = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(1000);
  const [middle, setMiddle] = useState(at.offset);
  useEffect(() => {
    const el = scroller.current!;
    const sized = new ResizeObserver(() => setWidth(Math.max(320, el.clientWidth - side.current!.offsetWidth)));
    sized.observe(el);
    return () => sized.disconnect();
  }, []);

  const base = dayWidth(view, width);
  const ppd = base * zoom;
  const total = line.end - line.start;

  const unitAt = (offset: number) => line.units.find((u) => u.offset === offset) ?? line.units.find((u) => u.offset === 0)!;
  const shown = unitAt(middle);

  // Zooming keeps the day under the pointer (or the middle of the chart) where it is.
  const left = useRef(0);
  const anchor = useRef<number | null>(null);
  const drawn = useRef(ppd);
  useLayoutEffect(() => {
    const before = drawn.current;
    drawn.current = ppd;
    const x = anchor.current ?? width / 2;
    anchor.current = null;
    if (before === ppd) return;
    const el = scroller.current!;
    el.scrollLeft = ((left.current + x) / before) * ppd - x;
    left.current = el.scrollLeft;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only a change of zoom re-anchors
  }, [zoom]);
  const zoomed = useRef(onZoom);
  useEffect(() => { zoomed.current = onZoom; });
  useEffect(() => {
    const el = scroller.current!;
    const under = (clientX: number) => Math.max(0, clientX - el.getBoundingClientRect().left - side.current!.offsetWidth);
    let spread = 0;
    const apart = (t: TouchList) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      anchor.current = under(e.clientX);
      zoomed.current(Math.exp(-e.deltaY * 0.012));
    };
    const start = (e: TouchEvent) => { spread = e.touches.length === 2 ? apart(e.touches) : 0; };
    const move = (e: TouchEvent) => {
      if (e.touches.length !== 2 || !spread) return;
      e.preventDefault();
      const now = apart(e.touches);
      anchor.current = under((e.touches[0].clientX + e.touches[1].clientX) / 2);
      zoomed.current(now / spread);
      spread = now;
    };
    el.addEventListener("wheel", wheel, { passive: false });
    el.addEventListener("touchstart", start, { passive: true });
    el.addEventListener("touchmove", move, { passive: false });
    return () => {
      el.removeEventListener("wheel", wheel);
      el.removeEventListener("touchstart", start);
      el.removeEventListener("touchmove", move);
    };
  }, []);

  // Day view opens at 7 am rather than midnight.
  const lead = view === "day" ? 7 / 24 : 0;
  function onScroll() {
    left.current = scroller.current!.scrollLeft;
    const day = line.start + (scroller.current!.scrollLeft + width / 2) / ppd;
    const unit = line.units.findLast((u) => u.start <= day) ?? line.units[0];
    if (unit.offset !== middle) { setMiddle(unit.offset); onVisible(unit.offset); }
  }

  // Scroll to a period: gliding when only the period changed, at once on a new view or width.
  const last = useRef<{ view: View; n: number } | null>(null);
  useEffect(() => {
    const el = scroller.current!;
    const asked = !last.current || last.current.view !== view || last.current.n !== at.n;
    const glide = last.current?.view === view && asked && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    last.current = { view, n: at.n };
    const target = unitAt(asked ? at.offset : middle);
    drawn.current = ppd;
    el.scrollTo({ left: (target.start - line.start + lead) * ppd, behavior: glide ? "smooth" : "auto" });
    if (!glide) { setMiddle(target.offset); onVisible(target.offset); }
    left.current = el.scrollLeft;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only a new request, view or width moves the chart
  }, [view, at.n, base]);

  // One colour per course, by its position in the backend's list; skills and goals are teal.
  const courses = data.rows.filter((r) => r.group === "courses");
  const termCodes = courses.filter((r) => r.subtitle.includes("· current,")).map((r) => r.courseCode);
  const allCodes = courses.map((r) => r.courseCode);
  const codeColour = (code: string) => courseColourOf(code, termCodes.includes(code) ? termCodes : allCodes).hex;
  const colourOf = (rowId: string) => (rowId.startsWith("course:") ? codeColour(rowId.slice(7)) : TONES.teal.hex);
  const itemColour = (item: TimelineItem, row: Row) => {
    if (row.goal) return row.colour;
    if (item.test === "agent" || item.test === "student") return TEST_COLOURS[item.test];
    if (item.rowId.startsWith("course:")) return colourOf(item.rowId);
    // workbook work names its course in its first line
    const code = item.rowId.startsWith("due:") ? item.contents[0]?.meta : undefined;
    return code && allCodes.includes(code) ? codeColour(code) : item.rowId.startsWith("due:") ? row.colour : TONES.teal.hex;
  };
  const names = new Map(data.rows.map((r) => [r.id, r.courseCode ? `${r.courseCode} · ${r.name}` : r.name]));

  // Lay out: group headings, their rows, and for stacked rows the lane of each item.
  const rows = chartRows(data, view, closed);
  const minDays = 66 / ppd;
  // Week squeezes 8 am to 6 pm into a day's column; Day draws sessions at their real hours.
  const placed = (item: TimelineItem) => (view === "week" && item.type === "session" ? sessionSpan(item) : span(item));
  let height = 0;
  const heads: { id: Group; label: string; count: number; top: number }[] = [];
  const bands: { label: string; top: number; height: number }[] = [];
  const subHeads: { row: Row; top: number }[] = [];
  const lines: { row: Row; top: number; height: number; marks: { item: TimelineItem; a: number; b: number; lane: number }[] }[] = [];
  for (const group of GROUPS) {
    const members = rows.filter((r) => r.group === group.id);
    if (!members.length && !closed[group.id]) continue;
    const top = height;
    heads.push({ id: group.id, label: group.label, count: closed[group.id] ? 0 : members.length, top });
    height += GROUP_HEIGHT;
    for (const row of members) {
      if (row.goal) {
        subHeads.push({ row, top: height });
        height += GROUP_HEIGHT;
        if (row.folded) continue;
      }
      const ends: number[] = [];
      const marks = row.items
        .map((item) => { const [a, b] = placed(item); return { item, a, b: row.laned ? Math.max(b, a + minDays) : b, lane: 0 }; })
        .filter((m) => m.b > line.start && m.a < line.end)
        .sort((x, y) => x.a - y.a);
      if (row.laned) {
        for (const m of marks) {
          const free = ends.findIndex((end) => end <= m.a + 1e-6);
          m.lane = free < 0 ? ends.length : free;
          ends[m.lane] = m.b;
        }
      }
      const tall = row.laned ? Math.max(row.goal ? 72 : ROW_HEIGHT, 12 + Math.max(1, ends.length) * LANE) : ROW_HEIGHT;
      lines.push({ row, top: height, height: tall, marks });
      height += tall;
    }
    bands.push({ label: group.band, top, height: height - top });
  }

  const x = (day: number) => percentAt(day, line);
  const isCurrent = (c: { start: number; end: number }) => now >= c.start && now < c.end;
  const columnStyle = (c: { start: number; end: number }) => ({ left: `${x(c.start)}%`, width: `${x(c.end) - x(c.start)}%` });
  const body = useRef<HTMLDivElement>(null);
  const movable = (item: TimelineItem) => view === "week" && !editing && item.type === "session" && Boolean(item.studyBlock && item.eventId && item.version)
    && item.progress < 100 && dayIndex(item.start) > dayIndex(clock);
  function drag(e: React.PointerEvent<HTMLButtonElement>, item: TimelineItem) {
    const items = new Map(lines.flatMap((l) => l.marks.map((m) => [m.item.id, m.item])));
    dragBlock(e, (x, onto) => {
      const other = onto ? items.get(onto) : undefined;
      if (other && other.id !== item.id && movable(other)) return onSwap(item, other);
      onMove(item, Math.floor(line.start + (x - body.current!.getBoundingClientRect().left) / ppd));
    });
  }
  const daysOf = (c: { start: number; end: number }) => Array.from({ length: Math.max(1, Math.ceil(c.end) - Math.ceil(c.start)) }, (_, i) => Math.floor(c.start) + i);
  // Edit mode works on whole days: Day view gets one target per day, not one per hour.
  const targets = view === "day" ? line.units.map((u) => ({ start: u.start, end: u.end, label: u.label })) : line.columns.map((c) => ({ start: c.start, end: c.end, label: `${c.label} ${c.sub}` }));
  const inRange = blocks.filter((b) => b.to > line.start && b.from < line.end);
  const detailEnd = data.planTo ? Math.floor(dayIndex(`${data.planTo}T00:00`)) + 1 : null;
  const inShown = lines.reduce((n, l) => n + l.marks.filter((m) => m.b > shown.start && m.a < shown.end).length, 0);
  const title = view === "week" ? `Week ${weekOfTerm(shown.start)}` : view === "month" || view === "day" ? shown.title : null;
  const showNow = now >= line.start && now < line.end;
  const tests = [...new Set(data.items.map((i) => i.test).filter((t) => t === "agent" || t === "student"))];

  return (
    <>
      <section aria-label="Timeline" className="relative isolate min-w-0 overflow-hidden rounded-xl border border-fill bg-surface">
        <div ref={scroller} onScroll={onScroll} role="region" aria-label="Scroll sideways and down to see more" tabIndex={0}
          className="relative max-h-[calc(100vh-300px)] min-[1320px]:max-h-[calc(100vh-280px)] min-h-[300px] overflow-auto focus-visible:-outline-offset-2!">
          <div className="flex w-max min-w-full">
            <div ref={side} className="sticky left-0 z-[6] w-[188px] shrink-0 border-r border-fill bg-surface md:w-[232px]">
              <div className="sticky top-0 z-[7] flex h-[44px] items-center justify-between gap-2 border-b border-fill bg-surface px-4">
                <b className="text-sm text-ink"><SideTitle title={title} view={view} offset={shown.offset} /></b>
                <span className="text-xs text-muted">{inShown} {inShown === 1 ? "item" : "items"}</span>
              </div>
              <div className="flex">
                <div className="relative w-[38px] shrink-0 border-r border-fill bg-page">
                  {bands.map((b) => (
                    <span key={b.label} aria-hidden className="absolute inset-x-0 flex items-center justify-center overflow-hidden border-t border-line" style={{ top: b.top, height: b.height }}>
                      <span className="-rotate-90 text-[13px] font-bold tracking-[0.02em] whitespace-nowrap text-text">{b.height > 70 ? b.label : ""}</span>
                    </span>
                  ))}
                </div>
                <div className="min-w-0 flex-1">
                  {GROUPS.flatMap((g) => {
                    const head = heads.find((h) => h.id === g.id);
                    if (!head) return [];
                    return [
                      <button key={g.id} type="button" aria-expanded={!closed[g.id]} onClick={() => onToggleGroup(g.id)}
                        className="flex w-full scroll-mt-60 items-center gap-2 border-t border-fill bg-page px-3.5 text-left hover:bg-hover focus-visible:-outline-offset-2!" style={{ height: GROUP_HEIGHT }}>
                        <span aria-hidden className={cn("w-3 text-[11px] text-muted", closed[g.id] && "-rotate-90")}>▾</span>
                        <span className="min-w-0 flex-1 truncate text-[11px] font-extrabold tracking-[0.08em] text-sub uppercase">{head.label}</span>
                        {head.count > 0 && <span className="text-[11px] font-bold text-muted">{head.count}</span>}
                      </button>,
                      ...rows.filter((r) => r.group === g.id).flatMap((r) => {
                        const l = lines.find((x) => x.row.id === r.id);
                        return [
                          r.goal && (
                            <button key={`head:${r.id}`} type="button" aria-expanded={!r.folded} onClick={() => onToggleGroup(r.id)}
                              className="flex w-full scroll-mt-60 items-center gap-2 border-t border-fill bg-page pr-3.5 pl-[22px] text-left hover:bg-hover focus-visible:-outline-offset-2!" style={{ height: GROUP_HEIGHT }}>
                              <span aria-hidden className={cn("w-3 text-[11px] text-muted", r.folded && "-rotate-90")}>▾</span>
                              <span aria-hidden className="size-2.5 shrink-0 rounded-[3px]" style={{ background: r.colour }} />
                              <span title={r.goal.name} className="min-w-0 flex-1 truncate text-xs font-extrabold" style={{ color: deep(r.colour) }}>{r.goal.name}</span>
                            </button>
                          ),
                          l && (
                        <div key={l.row.id} className="flex w-full items-center gap-2.5 border-t border-fill px-3.5" style={{ height: l.height }}>
                          <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-[9px] max-md:hidden" style={{ background: `${l.row.colour}24`, color: deep(l.row.colour) }}>
                            <g.Icon className="size-4" />
                          </span>
                          <span className="flex min-w-0 flex-1 flex-col">
                            <span title={l.row.name} className="truncate text-sm leading-tight font-bold text-ink">{l.row.name}</span>
                            <span title={l.row.sub} className="truncate text-[11px] text-muted">{l.row.sub}</span>
                          </span>
                          {l.row.pct && <span className={cn("shrink-0 text-xs font-bold tabular-nums", l.row.pct === "Done" ? "text-ink" : "text-muted")}>{l.row.pct}</span>}
                        </div>
                          ),
                        ];
                      }),
                    ];
                  })}
                </div>
              </div>
            </div>

            <div className="relative shrink-0" style={{ width: Math.round(total * ppd) }}>
              <div className="sticky top-0 z-[5] h-[44px] border-b border-fill bg-surface">
                {line.columns.map((c) => (
                  <span key={c.start} style={columnStyle(c)}
                    className={cn("absolute inset-y-0 flex flex-col items-center justify-center gap-0.5", isCurrent(c) ? "rounded-t-[10px] bg-ink text-white" : "border-l border-fill text-sub")}>
                    <b className="text-[13px] leading-none">{c.label}</b>
                    <span className={cn("text-[10px] whitespace-nowrap", isCurrent(c) ? "text-line-strong" : "text-muted")}>{c.sub}</span>
                  </span>
                ))}
              </div>
              <div ref={body} className="relative" style={{ height }}>
                {subHeads.map((h) => <div key={h.row.id} className="absolute inset-x-0 border-t border-fill bg-page" style={{ top: h.top, height: GROUP_HEIGHT }} />)}
                {heads.map((h) => <div key={h.id} className="absolute inset-x-0 border-t border-fill bg-page" style={{ top: h.top, height: GROUP_HEIGHT }} />)}
                {lines.map((l) => <div key={l.row.id} className="absolute inset-x-0 border-t border-fill" style={{ top: l.top, height: l.height }} />)}
                {line.columns.map((c, i) => (
                  <span key={c.start} style={columnStyle(c)} className={cn("pointer-events-none absolute inset-y-0", i > 0 && "border-l border-fill", isCurrent(c) && "bg-ink/[0.035]")} />
                ))}
                {inRange.map((b) => (
                  <div key={`off:${b.from}`} className="pointer-events-none absolute inset-y-0 flex justify-center border-l border-line bg-[repeating-linear-gradient(135deg,rgba(110,110,125,0.14)_0_6px,rgba(110,110,125,0.05)_6px_12px)] pt-2.5"
                    style={columnStyle({ start: b.from, end: b.to })}>
                    {(b.to - b.from) * ppd >= 76 && <span className="sticky top-16 h-fit rounded-full bg-surface px-2.5 py-0.5 text-[11px] font-extrabold whitespace-nowrap text-muted shadow-sm">Not studying</span>}
                  </div>
                ))}
                {lines.filter((l) => l.row.goal).flatMap((l) => {
                  const place = (from: number, to: number) => ({ top: l.top + 6, height: l.height - 12, left: `calc(${x(from)}% + 2px)`, width: `calc(${x(to) - x(from)}% - 4px)` });
                  const wide = (from: number, to: number) => (to - from) * ppd > 200;
                  const pill = "sticky left-[204px] flex max-w-[440px] flex-col gap-0.5 rounded-[10px] px-3.5 py-2 md:left-[248px]";
                  const soon = detailEnd === null ? null : Math.max(detailEnd, today + 1);
                  return [
                    soon !== null && soon < line.end && (
                      <div key={`adaptive:${l.row.id}`} className={cn("pointer-events-none absolute flex items-center rounded-xl border-[1.5px] border-dashed", !wide(soon, line.end) && "justify-center overflow-hidden")}
                        style={{ ...place(soon, line.end), borderColor: `${l.row.colour}88`, backgroundImage: `repeating-linear-gradient(135deg, ${l.row.colour}26 0 7px, ${l.row.colour}0a 7px 14px)` }}>
                        {wide(soon, line.end) ? (
                          <span className={cn(pill, "bg-surface/95 shadow-sm")}>
                            <b className="text-sm leading-tight" style={{ color: deep(l.row.colour) }}>Adaptive plan in the making</b>
                            <span className="text-xs text-sub">Your plan keeps updating as you progress. Study time is scheduled in detail only up to {formatDay(soon - 1)}.</span>
                          </span>
                        ) : <b className="px-1 text-center text-[11px]">Adaptive</b>}
                      </div>
                    ),
                    ...inRange.map((b) => (
                      <div key={`busy:${l.row.id}:${b.from}`} className="pointer-events-none absolute flex items-center justify-center overflow-hidden rounded-xl border border-line-strong bg-hover text-center"
                        style={place(Math.max(b.from, line.start), Math.min(b.to, line.end))}>
                        <span className="flex flex-col px-1">
                          <b className="text-[11px] leading-tight text-muted">Occupied elsewhere</b>
                          {wide(b.from, b.to) && <span className="text-xs text-muted">You marked these days as not studying.</span>}
                        </span>
                      </div>
                    )),
                  ];
                })}
                {lines.flatMap((l) => l.marks.map((m) => (
                  <Mark onDrag={movable(m.item) ? drag : undefined} key={`${l.row.id}:${m.item.id}`} {...m} row={l.row} rowTop={l.top} range={line} view={view} colour={itemColour(m.item, l.row)}
                    rowName={names.get(m.item.rowId) ?? l.row.name} selected={m.item.id === selected} onSelect={onSelect} />
                )))}
                {editing && view !== "year" && targets.filter((c) => c.end > today).map((c) => (
                  <button key={`edit:${c.start}`} type="button" style={columnStyle(c)} onClick={() => onToggleDays(daysOf(c).filter((d) => d >= today))}
                    aria-label={`Mark or unmark ${c.label} as not studying`}
                    className="absolute inset-y-0 z-[4] scroll-mt-60 hover:bg-accent/10 focus-visible:-outline-offset-2!" />
                ))}
                {showNow && <span aria-hidden className="now-marker pointer-events-none absolute inset-y-0 z-[3] -ml-px w-0.5 bg-ink" style={{ left: `${x(now)}%` }} />}
                {showNow && (
                  <span className="now-marker pointer-events-none absolute -top-px z-[3] -translate-x-1/2 rounded-full bg-ink px-[7px] py-px text-[10px] font-extrabold whitespace-nowrap text-white" style={{ left: `${x(now)}%` }}>
                    {bySession(view) ? `Now ${clock.getHours()}:${String(clock.getMinutes()).padStart(2, "0")}` : "Now"}
                  </span>
                )}
              </div>
            </div>
          </div>
        </div>
        {inShown === 0 && (
          <div role="status" className="absolute top-[120px] right-6 left-[212px] z-[4] flex flex-col items-center gap-2 text-center text-sm text-muted md:left-[256px]">
            <p>Nothing planned for this {view} yet.</p>
            <ScheduleNow />
          </div>
        )}
      </section>
      <ChartTip />
      <Legend courses={termCodes.flatMap((code) => (code ? [{ code, colour: codeColour(code) }] : []))} tests={tests}
        goals={rows.flatMap((r) => (r.goal ? [{ id: r.goal.id, name: `${r.sub}${r.goal.id === "other" ? "" : `: ${r.goal.name}`}`, colour: r.colour }] : []))} />
    </>
  );
}

/** "Monday", "Week 13", "Dec", "Semester 3" or "Year 2": what the chart is showing. */
function SideTitle({ title, view, offset }: { title: string | null; view: View; offset: number }) {
  const semester = useApi<User>("/api/me").data?.semester;
  if (title) return title;
  if (!semester) return view === "year" ? "Year" : "Semester";
  return view === "year" ? `Year ${Math.ceil(semester / 2) + offset}` : `Semester ${semester + offset}`;
}

function Legend({ courses, tests, goals }: { courses: { code: string; colour: string }[]; tests: string[]; goals: { id: string; name: string; colour: string }[] }) {
  const item = "flex items-center gap-1.5";
  const square = "size-2.5 rounded-[3px]";
  const bar = "h-2.5 w-[18px] rounded-[3px]";
  const gem = "size-[9px] rotate-45 rounded-[1px]";
  return (
    <ul aria-label="Legend" role="list" className="flex flex-wrap items-center gap-x-[18px] gap-y-2 text-[13px] text-sub">
      {courses.map((c) => (
        <li key={c.code} className={item}><span aria-hidden className={square} style={{ background: c.colour }} /><span translate="no">{c.code}</span></li>
      ))}
      {goals.map((g) => <li key={g.id} className={item}><span aria-hidden className={square} style={{ background: g.colour }} />{g.name}</li>)}
      <li aria-hidden className="h-3.5 w-px bg-line-strong" />
      <li className={item}><span aria-hidden className={cn(bar, "bg-sub")} />Done</li>
      <li className={item}><span aria-hidden className={cn(bar, "border border-line-strong bar-stripes")} />Left to do</li>
      <li className={item}><span aria-hidden className={cn(bar, "border border-line-strong bg-surface bar-dots")} />Planned</li>
      <li className={item}><span aria-hidden className={cn(gem, "bg-sub")} />Quiz or exam</li>
      {tests.includes("agent") && <li className={item}><span aria-hidden className={square} style={{ background: TEST_COLOURS.agent }} />{ASSISTANT_NAME} test</li>}
      {tests.includes("student") && <li className={item}><span aria-hidden className={square} style={{ background: TEST_COLOURS.student }} />Your exam</li>}
      <li className={item}><span aria-hidden className={cn(bar, "border border-dashed border-faint bg-[repeating-linear-gradient(135deg,#d9d9d9_0_3px,#f5f5f5_3px_6px)]")} />Adaptive plan</li>
      <li className={item}><span aria-hidden className={cn(bar, "border border-line-strong bg-hover")} />Occupied elsewhere</li>
      <li className={item}><span aria-hidden className="h-3 w-0.5 bg-ink" />Now</li>
    </ul>
  );
}

/** The item's clock time, "18:00 to 18:45", or "" when it only has a date. */
function clockText(item: TimelineItem) {
  const from = item.start.slice(11, 16);
  const to = (item.until ?? item.end ?? "").slice(11, 16);
  return !from || from === "00:00" ? "" : to && to !== from && to !== "00:00" ? `${from} to ${to}` : from;
}

/** One clickable bar, session dot or diamond. */
function Mark({ item, a, b, lane, row, rowTop, range, view, colour, rowName, selected, onSelect, onDrag }: {
  item: TimelineItem;
  /** The days it is drawn over; in a stacked row at least wide enough to read. */
  a: number;
  b: number;
  lane: number;
  row: Row;
  rowTop: number;
  range: { start: number; end: number };
  view: View;
  colour: string;
  rowName: string;
  selected: boolean;
  onSelect: (id: string) => void;
  /** Set when this study block can be dragged to another day. */
  onDrag?: (e: React.PointerEvent<HTMLButtonElement>, item: TimelineItem) => void;
}) {
  const [start, end] = span(item);
  const done = item.progress === 100;
  const partial = item.progress > 0 && !done;
  const state = done ? "done" : partial ? `${item.progress}% done` : "not started";
  const by = item.test === "agent" ? ` · scheduled by ${ASSISTANT_NAME}` : item.test === "student" ? " · added by you" : "";
  const days = item.type === "marker" || item.type === "session" ? formatDay(start) : `${formatDay(start)} to ${formatDay(end - 1)}`;
  const when = `${days}${item.type !== "topic" && clockText(item) ? `, ${clockText(item)}` : ""}${by}${done ? " · done" : partial ? ` · ${item.progress}% done` : ""}`;
  const code = row.id === "all" ? item.rowId.slice(7) : "";
  const label = code ? `${code} · ${item.type === "session" ? item.label.replace(new RegExp(`^${code}\\s*·\\s*`), "") : rowName.replace(`${code} · `, "")}` : item.label;
  const name = row.laned && !code ? `${item.label} · ${rowName}` : code ? label : item.label;
  const common = {
    type: "button" as const, "aria-pressed": selected, onClick: () => onSelect(item.id),
    "aria-label": `${name}, ${rowName}, ${days}${by}, ${state}`, "data-tip": name, "data-sub": when, "data-colour": colour,
  };
  const outline = selected && "outline-2 outline-offset-2 outline-ink";

  if (!row.laned && (item.type === "session" || item.type === "marker")) {
    const dot = item.type === "session";
    const at = percentAt(dot ? (a + b) / 2 : a, range);
    return (
      <button {...common} style={{ top: rowTop + (dot ? 5 : 17), left: `calc(${at}% - 6px)`, ...(done ? { background: dot ? colour : deep(colour) } : dot ? { borderColor: colour } : diamond(colour, false)) }}
        className={cn("absolute z-[2] size-3 scroll-mt-60 before:absolute before:-inset-1.5 hover:brightness-90",
          dot ? cn("rounded-full", !done && "border-2 bg-surface", item.provisional && "border-dashed opacity-60") : "rotate-45 rounded-[2px]", outline)} />
    );
  }

  const from = Math.max(a, range.start);
  const to = Math.min(b, range.end);
  const left = percentAt(from, range);
  const width = percentAt(to, range) - left;
  const text = partial && !row.laned ? `${label} · ${item.progress}%` : label;
  // Solid when done, striped for what is left, dashed diagonals for an event not started, dots when planned.
  // a later week's outline (not on the calendar yet): a faint dashed bar
  const look: React.CSSProperties = item.provisional ? { border: `1.5px dashed ${colour}66`, backgroundColor: "var(--color-surface)" }
    : done ? { background: colour }
    : partial ? { backgroundImage: `repeating-linear-gradient(90deg, ${colour}33 0 2px, var(--color-surface) 2px 5px)` }
    : item.type === "event" ? { border: `1.5px dashed ${colour}`, backgroundImage: `repeating-linear-gradient(135deg, ${colour}1a 0 4px, var(--color-surface) 4px 8px)` }
    : { border: `1px solid ${colour}55`, backgroundColor: "var(--color-surface)", backgroundImage: `radial-gradient(${colour}80 1.1px, transparent 1.3px)`, backgroundSize: "6px 6px" };
  // a week has no use for the filled share of a bar that runs far past it
  const fill = bySession(view) ? item.progress : Math.max(0, Math.min(100, ((start + ((end - start) * item.progress) / 100 - from) / (to - from)) * 100));

  return (
    <button {...common} data-drag={onDrag ? item.id : undefined} onPointerDown={onDrag && ((e) => onDrag(e, item))}
      style={{ top: rowTop + (row.laned ? 7 + lane * LANE : 9), height: row.laned ? 20 : 28, left: `calc(${left}% + 2px)`, width: `calc(${width}% - 4px)`, ...look }}
      className={cn("absolute z-[1] flex scroll-mt-60 items-center overflow-hidden text-left hover:brightness-95",
        onDrag && "cursor-grab touch-none select-none", a >= range.start && "rounded-l-lg", b <= range.end && "rounded-r-lg",
        item.provisional && "opacity-70", outline)}>
      {partial && <span aria-hidden className="absolute inset-y-0 left-0 rounded-lg" style={{ width: `${fill}%`, background: colour }} />}
      {/* Labels on a solid fill sit on a white pill so they stay readable on every colour. */}
      <span className={cn("relative truncate font-bold", row.laned ? "text-[11px]" : "text-xs",
        done || partial ? "ml-1 rounded-full bg-surface px-1.5 leading-4 text-ink shadow-sm" : "px-2")}
        style={done || partial ? undefined : { color: `color-mix(in srgb, ${colour} 55%, #000)` }}>
        {text}
      </span>
    </button>
  );
}
