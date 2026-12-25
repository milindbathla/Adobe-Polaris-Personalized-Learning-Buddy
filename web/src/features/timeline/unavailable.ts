/** Turns the days marked in Edit mode into the calendar changes that get there. */
import { dayIndex, isoAt } from "./timeline-math";
import type { BlockedDays } from "./types";

const first = (b: BlockedDays) => dayIndex(`${b.from}T00:00`);
const after = (b: BlockedDays) => dayIndex(`${b.to}T00:00`) + 1;
export const daysIn = (b: BlockedDays) => Array.from({ length: Math.round(after(b) - first(b)) }, (_, i) => first(b) + i);

/** Marked days as unbroken runs, [from, to). */
export function runs(days: Iterable<number>) {
  const out: { from: number; to: number }[] = [];
  for (const d of [...new Set(days)].sort((a, b) => a - b)) {
    const last = out.at(-1);
    if (last && last.to === d) last.to = d + 1;
    else out.push({ from: d, to: d + 1 });
  }
  return out;
}

/** An event stays when all its days from today on are still marked; the rest are removed and what is left is added. */
export function changes(blocked: BlockedDays[], marked: Set<number>, today: number) {
  const kept = blocked.filter((b) => !b.removable || daysIn(b).every((d) => d < today || marked.has(d)));
  const covered = new Set(kept.flatMap(daysIn));
  // Written with the local offset, not as UTC: the planner reads the calendar day of an all-day event from the string.
  const instant = (day: number, time: string) => {
    const date = isoAt(day).slice(0, 10);
    const off = -new Date(`${date}T${time}`).getTimezoneOffset();
    const two = (n: number) => String(Math.floor(n)).padStart(2, "0");
    return `${date}T${time}:00${off < 0 ? "-" : "+"}${two(Math.abs(off) / 60)}:${two(Math.abs(off) % 60)}`;
  };
  return {
    remove: blocked.filter((b) => !kept.includes(b)).map((b) => b.eventId),
    add: runs([...marked].filter((d) => d >= today && !covered.has(d)))
      .map((r) => ({ start: instant(r.from, "00:00"), end: instant(r.to - 1, "23:59") })),
  };
}
