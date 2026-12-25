// Run: node --experimental-strip-types src/features/timeline/timeline-math.check.ts
import assert from "node:assert/strict";
// @ts-expect-error Node needs the .ts extension; tsconfig does not allow it.
import { dayIndex, formatDay, isoAt, percentAt, viewRange, visibleFill, weekOfTerm } from "./timeline-math.ts";

assert.ok(Math.abs(dayIndex(new Date("2026-11-28T10:40:00")) - 89.444) < 0.001);
assert.equal(dayIndex("2026-12-01T00:00"), 92);
assert.equal(isoAt(92), "2026-12-01T00:00");
assert.equal(formatDay(dayIndex(isoAt(84.15))), "23 Nov");

const NOW = new Date("2026-11-28T10:40:00");
assert.equal(viewRange("week", 0, NOW).label, "23 Nov to 29 Nov");
assert.equal(viewRange("week", 1, NOW).label, "30 Nov to 6 Dec");
const day = viewRange("day", 1, NOW);
assert.equal(day.label, "Sun 29 Nov");
assert.equal(day.columns.length, 24);
assert.equal(day.columns[13].label, "1 pm");
assert.equal(day.end - day.start, 1);
const month = viewRange("month", 0, NOW);
assert.equal(month.label, "Nov 2026");
assert.equal(month.columns[0].label, "26 Oct");
assert.equal(month.columns.length, 6);
assert.equal(viewRange("month", 2, NOW).label, "Jan 2027");
assert.equal(viewRange("semester", 0, NOW).label, "ODD term 2026 · Jul to Dec");
assert.equal(viewRange("semester", 1, NOW).label, "EVEN term 2027 · Jan to Jun");
assert.equal(viewRange("semester", -1, NOW).label, "EVEN term 2026 · Jan to Jun");
assert.equal(viewRange("year", 0, NOW).label, "Jul 2026 to Jun 2027");
assert.equal(viewRange("year", 0, new Date("2027-03-01T00:00")).label, "Jul 2026 to Jun 2027");
for (const v of ["day", "week", "month", "semester", "year"] as const) {
  const r = viewRange(v, 0, NOW);
  assert.ok(r.start <= dayIndex(NOW) && dayIndex(NOW) < r.end, `${v} contains now`);
}

assert.equal(percentAt(56, { start: 0, end: 112 }), 50);
assert.equal(visibleFill(0, 100, 60, 50, 100), 20);
assert.equal(visibleFill(0, 100, 20, 50, 100), 0);
// 29 Jun 2026 opens the ODD term; 30 Nov is its week 23
assert.equal(weekOfTerm(dayIndex("2026-06-29T00:00")), 1);
assert.equal(weekOfTerm(dayIndex("2026-12-05T10:00")), 23);
console.log("timeline-math ok");
