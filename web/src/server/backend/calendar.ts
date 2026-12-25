/** Calendar reads (CA01) with recurring events expanded into occurrences inside the requested window. */
import { gateway } from "./client";

export interface CalendarEvent {
  id: string;
  event_id: string;
  type: string;
  subtype: string | null;
  title: string;
  start: string;
  end: string;
  all_day: boolean;
  rrule: string | null;
  busy: string;
  lock: "HARD" | "SOFT" | "FLEXIBLE";
  links: { course_code: string | null; topic_ids: string[]; skill_ids: string[]; goal_ids: string[]; ref_id?: string | null };
  status: string;
  source: string;
  created_by: string;
  plan_version: number | null;
  version: number;
}

export interface Occurrence extends CalendarEvent {
  /** This occurrence's own start and end (equal to start/end for a one-off event). */
  at: Date;
  until: Date;
}

const DAY = 86_400_000;
const WEEKDAY: Record<string, number> = { SU: 0, MO: 1, TU: 2, WE: 3, TH: 4, FR: 5, SA: 6 };

function parseUntil(v: string) {
  const m = v.match(/^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2}))?/);
  if (!m) return null;
  return new Date(`${m[1]}-${m[2]}-${m[3]}T${m[4] ?? "23"}:${m[5] ?? "59"}:${m[6] ?? "59"}+05:30`);
}

/** RRULE subset used by the calendar seeds: FREQ=DAILY|WEEKLY, INTERVAL, BYDAY, UNTIL, COUNT. Anything else is
 *  treated as a one-off at its base time (shown, never invented). */
export function expand(ev: CalendarEvent, from: Date, to: Date): Occurrence[] {
  const start = new Date(ev.start);
  const dur = new Date(ev.end).getTime() - start.getTime();
  const one = (at: Date): Occurrence => ({ ...ev, at, until: new Date(at.getTime() + dur) });
  if (!ev.rrule) return start < to && start.getTime() + dur > from.getTime() ? [one(start)] : [];
  const rule = Object.fromEntries(ev.rrule.split(";").map((p) => p.split("=") as [string, string]));
  const freq = rule.FREQ;
  if (freq !== "DAILY" && freq !== "WEEKLY") return start < to && start.getTime() + dur > from.getTime() ? [one(start)] : [];
  const interval = Math.max(1, Number(rule.INTERVAL ?? 1));
  const until = rule.UNTIL ? parseUntil(rule.UNTIL) : null;
  const count = rule.COUNT ? Number(rule.COUNT) : Infinity;
  const days = freq === "WEEKLY" ? (rule.BYDAY ? rule.BYDAY.split(",").map((d) => WEEKDAY[d.slice(-2)]) : [start.getDay()]) : null;
  const out: Occurrence[] = [];
  let n = 0;
  for (let t = start.getTime(); t < to.getTime() && n < count && out.length < 500; t += DAY) {
    const d = new Date(t);
    if (until && d > until) break;
    const weekIndex = Math.floor((t - start.getTime()) / (7 * DAY));
    const hit = freq === "DAILY" ? Math.round((t - start.getTime()) / DAY) % interval === 0
      : days!.includes(d.getDay()) && weekIndex % interval === 0;
    if (!hit) continue;
    n += 1;
    if (t + dur > from.getTime()) out.push(one(d));
  }
  return out;
}

export async function events(studentId: string, from: Date, to: Date): Promise<Occurrence[]> {
  const r = await gateway<{ events: CalendarEvent[] }>("GET", `/calendar/students/${encodeURIComponent(studentId)}/events`,
    undefined, { query: { from: from.toISOString(), to: to.toISOString() } });
  return r.events
    .filter((e) => e.status !== "CANCELLED")
    .flatMap((e) => expand(e, from, to))
    .sort((a, b) => a.at.getTime() - b.at.getTime() || a.event_id.localeCompare(b.event_id));
}
