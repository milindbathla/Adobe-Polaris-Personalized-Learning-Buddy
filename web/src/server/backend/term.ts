/** Term and week arithmetic. Planner terms: EVEN = January to May, ODD = July to December. The KB holds exam weeks
 *  and breaks but no teaching-week dates, so "week N" is the calendar week counted from the term's first Monday. */
const DAY = 86_400_000;

export interface TermWindow { term: string; start: Date; end: Date; weeks: number }

const monday = (d: Date) => {
  const m = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  return new Date(m.getTime() - ((m.getDay() + 6) % 7) * DAY);
};

/** The planner term a date falls in (June counts with the EVEN term's recess). */
export function termAt(at: Date): TermWindow {
  const odd = at.getMonth() >= 6;
  const y = at.getFullYear();
  const first = new Date(y, odd ? 6 : 0, 1);
  // ODD ends with November (December is the winter break, as the planner's terms.term_end_date), EVEN with May
  const end = new Date(y, odd ? 11 : 5, 1);
  const start = monday(first);
  return { term: `${y}-${odd ? "ODD" : "EVEN"}`, start, end, weeks: Math.ceil((end.getTime() - start.getTime()) / (7 * DAY)) };
}

/** Week number (1-based) of a date within its term. */
export function weekOf(at: Date, t = termAt(at)) {
  return Math.floor((monday(at).getTime() - t.start.getTime()) / (7 * DAY)) + 1;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dm = (d: Date) => `${d.getDate()} ${MONTHS[d.getMonth()]}`;

/** Week rows for the Workbook: the current week and `back` weeks before it, newest last. */
export function weekRows(now: Date, back = 3) {
  const t = termAt(now);
  const current = weekOf(now, t);
  return Array.from({ length: back + 1 }, (_, i) => current - back + i).filter((n) => n >= 1).map((n) => {
    const from = new Date(t.start.getTime() + (n - 1) * 7 * DAY);
    return { n, range: `${dm(from)} to ${dm(new Date(from.getTime() + 6 * DAY))}`, from };
  });
}
