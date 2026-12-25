/** Pure date and position math. A "day index" counts days from a fixed Monday, 31 Aug 2026 (fractions = time of
 *  day); every range is relative to the `now` passed in. */
export type View = "day" | "week" | "month" | "semester" | "year";

export interface Column { start: number; end: number; label: string; sub: string }
export interface ViewRange { start: number; end: number; columns: Column[]; minColumn: number; title: string; label: string }

const DAY = 864e5;
const EPOCH = Date.UTC(2026, 7, 31);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** How far back each view can page from the current period (the timeline holds a year either side of now). */
export const MIN_OFFSET: Record<View, number> = { day: -14, week: -52, month: -12, semester: -2, year: -1 };

const dayOf = (y: number, month: number, date: number) => (Date.UTC(y, month, date) - EPOCH) / DAY;
const dateAt = (day: number) => new Date(EPOCH + Math.floor(day) * DAY);

/** Day index of a local calendar time, independent of the time zone. */
export function dayIndex(at: Date | string) {
  const d = new Date(at);
  return dayOf(d.getFullYear(), d.getMonth(), d.getDate()) + (d.getHours() * 60 + d.getMinutes()) / 1440;
}

/** Inverse of dayIndex: a local ISO date-time without a zone. */
export const isoAt = (day: number) => new Date(EPOCH + Math.round(day * 1440) * 60_000).toISOString().slice(0, 16);

export function formatDay(day: number) {
  const d = dateAt(day);
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
}

/**
 * The visible range for a view, `offset` periods away from the one containing `now`. Semesters follow the planner's
 * terms: EVEN = January to May, ODD = July to December (June belongs to the EVEN term's recess).
 */
export function viewRange(view: View, offset: number, now: Date): ViewRange {
  const columns = (starts: number[], end: number, text: (a: number, i: number) => [string, string]) =>
    starts.map((a, i) => {
      const [label, sub] = text(a, i);
      return { start: a, end: starts[i + 1] ?? end, label, sub };
    });
  const every7 = (from: number, count: number) => Array.from({ length: count }, (_, i) => from + 7 * i);
  // minColumn: the narrowest a column may get, in pixels, before the chart scrolls.
  const build = (starts: number[], end: number, minColumn: number, title: string, label: string, text: (a: number, i: number) => [string, string]) =>
    ({ start: starts[0], end, columns: columns(starts, end, text), minColumn, title, label });
  const today = Math.floor(dayIndex(now));
  const weekday = (day: number) => (dateAt(day).getUTCDay() + 6) % 7;
  const y = now.getFullYear();
  const m = now.getMonth();

  if (view === "day") {
    const s = today + offset;
    const full = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][weekday(s)];
    return build(Array.from({ length: 24 }, (_, h) => s + h / 24), s + 1, 50, full, `${WEEKDAYS[weekday(s)]} ${formatDay(s)}`,
      (_, h) => [`${h % 12 || 12} ${h < 12 ? "am" : "pm"}`, h === 0 ? `${WEEKDAYS[weekday(s)]} ${formatDay(s)}` : ""]);
  }
  if (view === "week") {
    const s = today - weekday(today) + 7 * offset;
    return build(WEEKDAYS.map((_, i) => s + i), s + 7, 118, offset === 0 ? "This week" : `Week of ${formatDay(s)}`,
      `${formatDay(s)} to ${formatDay(s + 6)}`, (a, i) => [WEEKDAYS[i], formatDay(a)]);
  }
  if (view === "month") {
    const first = dayOf(y, m + offset, 1);
    const last = dayOf(y, m + offset + 1, 0);
    const s = first - weekday(first);
    const e = last + 7 - weekday(last);
    const name = MONTHS[dateAt(first).getUTCMonth()];
    return build(every7(s, (e - s) / 7), e, 150, name, `${name} ${dateAt(first).getUTCFullYear()}`,
      (a) => [formatDay(a), `to ${formatDay(a + 6)}`]);
  }
  if (view === "year") {
    // Academic year: July to June.
    const from = (m >= 6 ? y : y - 1) + offset;
    return build(Array.from({ length: 12 }, (_, i) => dayOf(from, 6 + i, 1)), dayOf(from + 1, 6, 1), 150,
      `${from}-${String((from + 1) % 100).padStart(2, "0")}`, `Jul ${from} to Jun ${from + 1}`,
      (_, i) => [MONTHS[(6 + i) % 12], String(i < 6 ? from : from + 1)]);
  }
  // Terms in order: EVEN (Jan-Jun) then ODD (Jul-Dec) of each year.
  const index = y * 2 + (m >= 6 ? 1 : 0) + offset;
  const year = Math.floor(index / 2);
  const odd = index % 2 === 1;
  const first = dayOf(year, odd ? 6 : 0, 1);
  const end = dayOf(year, odd ? 12 : 6, 1);
  const s = first - weekday(first);
  const weeks = Math.ceil((end - s) / 7);
  return build(every7(s, weeks), s + 7 * weeks, 96, `${odd ? "ODD" : "EVEN"} term ${year}`,
    `${odd ? "ODD" : "EVEN"} term ${year} · ${odd ? "Jul to Dec" : "Jan to Jun"}`, (a, i) => [`Wk ${i + 1}`, formatDay(a)]);
}

/** Position of a day inside the range, in percent. */
export const percentAt = (day: number, range: { start: number; end: number }) =>
  ((day - range.start) / (range.end - range.start)) * 100;

/** Fill of the visible slice [from, to] of a bar [start, end] that is `progress` percent done. */
export function visibleFill(start: number, end: number, progress: number, from: number, to: number) {
  const doneTo = start + ((end - start) * progress) / 100;
  return Math.round(Math.max(0, Math.min(100, ((doneTo - from) / (to - from)) * 100)));
}

/** Week of the term a day falls in, as in the Semester view's "Wk n" columns. */
export function weekOfTerm(day: number) {
  // Day 0 is a Monday. A week belongs to the term its Sunday is in: a term's first week starts before 1 Jan or 1 Jul.
  const monday = Math.floor(day / 7) * 7;
  const term = viewRange("semester", 0, new Date(isoAt(monday + 6.5)));
  return Math.floor((monday - term.start) / 7) + 1;
}
